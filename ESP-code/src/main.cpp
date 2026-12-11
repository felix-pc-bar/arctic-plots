#include <Arduino.h>
#include <AccelStepper.h>
#include <ESP32Servo.h>

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <limits>

#include "ApltParser.h"
#include "JerkLimitedLine.h"
#include "PolargraphConfig.h"
#include "PolargraphKinematics.h"

namespace
{

const int M1_STEP_PIN = 6;
const int M1_DIR_PIN = 5;
const int M2_STEP_PIN = 4;
const int M2_DIR_PIN = 3;
const size_t kSerialLineSize = 192;
constexpr double kMaxManualJogDistanceMm = 100.0;

struct RuntimeSettings
{
	double maxSpeedMmPerSecond;
	double maxAccelerationMmPerSecond2;
	double maxJerkMmPerSecond3;
	int penUpAngle;
	int penDownAngle;
	double penSlewDegreesPerSecond;
	unsigned long penSettleMs;
};

RuntimeSettings runtimeSettings = {200.0, 500.0, 2000.0, 20, 80, 180.0, 250};
AccelStepper motor1(AccelStepper::DRIVER, M1_STEP_PIN, M1_DIR_PIN);
AccelStepper motor2(AccelStepper::DRIVER, M2_STEP_PIN, M2_DIR_PIN);
Servo penServo;
polargraph::PolargraphKinematics kinematics(polargraph_config::kAnchorSpacingMm);
polargraph::JerkLimitedLine trajectory;

const polargraph::CableLengths initialLengths = {
	polargraph_config::kOriginCableMm,
	polargraph_config::kOriginCableMm
};

polargraph::Point machinePosition = {0.0, 0.0};
polargraph::Point pendingMachineTarget = {0.0, 0.0};
bool machinePositionValid = false;
bool calibrated = false;
char serialLine[kSerialLineSize];
size_t serialLineLength = 0;
bool serialLineOverflow = false;

bool programActive = false;
bool versionSeen = false;
bool dimensionsSeen = false;
bool originSeen = false;
bool pagePositionSeen = false;
double pageWidth = 0.0;
double pageHeight = 0.0;
double pageOriginX = 0.0;
double pageOriginY = 0.0;
uint32_t instructionCount = 0;
uint32_t expectedSequence = 0;
uint32_t pendingSequence = 0;
uint32_t activeSessionId = 0;

bool commandActive = false;
bool motionActive = false;
bool manualJogPending = false;
bool waitingForPenSwap = false;
bool paused = false;
bool pauseRequested = false;
bool abortPending = false;
polargraph::Point manualJogTarget = {0.0, 0.0};
bool penIsDown = false;
int penCurrentAngle = 20;
int penTargetAngle = 20;
bool penServoMoving = false;
uint32_t lastServoStepMs = 0;
uint32_t servoReadyAtMs = 0;
uint32_t motionStartUs = 0;
uint32_t lastTrajectoryUpdateUs = 0;
uint32_t lastProgressReportMs = 0;
aplt::Instruction pendingInstruction = {};

void reportPosition(const char* prefix);

void writePen(bool down)
{
	const int targetAngle = down
		? runtimeSettings.penDownAngle
		: runtimeSettings.penUpAngle;
	if (penIsDown == down && penTargetAngle == targetAngle)
	{
		return;
	}

	penIsDown = down;
	penTargetAngle = targetAngle;
	penServoMoving = penCurrentAngle != penTargetAngle;
	if (!penServoMoving)
	{
		servoReadyAtMs = millis() + runtimeSettings.penSettleMs;
	}
	lastServoStepMs = millis();
}

void updatePenServo()
{
	if (!penServoMoving)
	{
		return;
	}

	const uint32_t now = millis();
	const uint32_t stepIntervalMs = static_cast<uint32_t>(
		std::max(1.0, std::ceil(1000.0 / runtimeSettings.penSlewDegreesPerSecond)));
	if (now - lastServoStepMs < stepIntervalMs)
	{
		return;
	}
	lastServoStepMs = now;
	penCurrentAngle += penTargetAngle > penCurrentAngle ? 1 : -1;
	penServo.write(penCurrentAngle);
	if (penCurrentAngle == penTargetAngle)
	{
		penServoMoving = false;
		servoReadyAtMs = now + runtimeSettings.penSettleMs;
	}
}

void stopMotors()
{
	// Discard pending pulse targets as well as speed when aborting mid-move.
	motor1.setCurrentPosition(motor1.currentPosition());
	motor2.setCurrentPosition(motor2.currentPosition());
}

bool updateMachinePositionFromSteps()
{
	const double stepsPerMm =
		polargraph_config::kStepsPerMm *
		polargraph_config::kEffectiveMotorCommandScale;
	const polargraph::CableLengths lengths = {
		initialLengths.left +
			static_cast<double>(motor1.currentPosition()) /
				(stepsPerMm * polargraph_config::kLeftPayoutStepSign),
		initialLengths.right +
			static_cast<double>(motor2.currentPosition()) /
				(stepsPerMm * polargraph_config::kRightPayoutStepSign)
	};

	machinePositionValid = kinematics.positionFromCableLengths(lengths, machinePosition);
	return machinePositionValid;
}

void sendError(uint32_t sequence, const char* message)
{
	stopMotors();
	motionActive = false;
	manualJogPending = false;
	commandActive = false;
	waitingForPenSwap = false;
	programActive = false;
	activeSessionId = 0;
	paused = false;
	pauseRequested = false;
	writePen(false);
	updateMachinePositionFromSteps();

	Serial.print("ERROR ");
	Serial.print(sequence);
	Serial.print(' ');
	Serial.println(message);
}

// Convert an absolute cable length into the nearest pulse count relative to
// the measured origin. Both trajectory tracking and endpoint settling use it.
bool cableStepTarget(double length, int payoutSign, long& steps)
{
	const double value = (length - polargraph_config::kOriginCableMm) *
		polargraph_config::kStepsPerMm * polargraph_config::kEffectiveMotorCommandScale * payoutSign;
	if (!std::isfinite(value) || std::abs(value) > std::numeric_limits<long>::max())
		return false;
	steps = std::lround(value);
	return true;
}

bool targetsFor(const polargraph::Point& point, long& left, long& right)
{
	polargraph::CableLengths lengths;
	return kinematics.cableLengthsForPosition(point, lengths) &&
		cableStepTarget(lengths.left, polargraph_config::kLeftPayoutStepSign, left) &&
		cableStepTarget(lengths.right, polargraph_config::kRightPayoutStepSign, right);
}

void trackSteps(AccelStepper& motor, long target)
{
	motor.moveTo(target);
	const double remaining = std::abs(static_cast<double>(target) - motor.currentPosition());
	// AccelStepper represents the pulse interval in whole microseconds.
	motor.setSpeed(std::min(1000000.0, remaining * 1000000.0 /
		polargraph_config::kTrajectoryUpdateIntervalUs));
}

bool beginMotion(
	const polargraph::Point& target,
	bool enforcePlotBounds)
{
	if (!machinePositionValid)
	{
		return false;
	}

	if (!trajectory.begin(
			machinePosition,
			target,
			runtimeSettings.maxSpeedMmPerSecond,
			runtimeSettings.maxAccelerationMmPerSecond2,
			runtimeSettings.maxJerkMmPerSecond3))
	{
		return false;
	}

	long left, right;
	if (!targetsFor(target, left, right) ||
		(enforcePlotBounds && (target.y < polargraph_config::kOriginDepthMm ||
		machinePosition.y < polargraph_config::kOriginDepthMm - 0.1)))
	{
		return false;
	}

	if (trajectory.durationSeconds() == 0.0)
	{
		machinePosition = target;
		return true;
	}

	motionStartUs = micros();
	lastTrajectoryUpdateUs = motionStartUs;
	lastProgressReportMs = millis();
	motionActive = true;
	return true;
}

void completeInstruction()
{
	if (pendingInstruction.opcode == aplt::Opcode::Goto ||
		pendingInstruction.opcode == aplt::Opcode::Draw)
	{
		pagePositionSeen = true;
	}

	commandActive = false;
	waitingForPenSwap = false;
	++expectedSequence;

	Serial.print("ACK ");
	Serial.println(pendingSequence);

	if (pauseRequested)
	{
		pauseRequested = false;
		paused = true;
		Serial.println("PAUSED");
	}
}

void beginPendingInstruction()
{
	if (!commandActive || motionActive || waitingForPenSwap || paused)
	{
		return;
	}
	if (penServoMoving || static_cast<int32_t>(millis() - servoReadyAtMs) < 0)
	{
		return;
	}

	switch (pendingInstruction.opcode)
	{
		case aplt::Opcode::Goto:
		case aplt::Opcode::Draw:
			if (!beginMotion(pendingMachineTarget, true))
			{
				sendError(pendingSequence, "move-outside-safe-workspace-or-motion-limits");
			}
			else if (trajectory.durationSeconds() == 0.0)
			{
				completeInstruction();
			}
			break;
		case aplt::Opcode::PenUp:
			completeInstruction();
			break;
		case aplt::Opcode::PenSwap:
			waitingForPenSwap = true;
			Serial.print("PEN_SWAP ");
			Serial.print(pendingSequence);
			Serial.print(' ');
			Serial.println(pendingInstruction.label);
			break;
		case aplt::Opcode::Done:
			commandActive = false;
			++expectedSequence;
			programActive = false;
			activeSessionId = 0;
			pauseRequested = false;
			paused = false;
			Serial.print("COMPLETE ");
			Serial.println(pendingSequence);
			break;
		default:
			sendError(pendingSequence, "invalid-pending-instruction");
			break;
	}
}

void updateMotion()
{
	if (!motionActive)
	{
		return;
	}

	const uint32_t now = micros();
	const uint32_t elapsedUs = now - motionStartUs;
	const double durationUs = trajectory.durationSeconds() * 1000000.0;
	const bool finished = elapsedUs >= durationUs;
	if (finished || now - lastTrajectoryUpdateUs >= polargraph_config::kTrajectoryUpdateIntervalUs)
	{
		polargraph::Point point = manualJogPending ? manualJogTarget : pendingMachineTarget;
		if (!finished)
		{
			polargraph::Point velocity;
			trajectory.sample((static_cast<double>(elapsedUs) +
				polargraph_config::kTrajectoryUpdateIntervalUs) / 1000000.0, point, velocity);
		}
		long left, right;
		if (!targetsFor(point, left, right))
		{
			sendError(pendingSequence, "invalid-cable-step-target");
			return;
		}
		if (left != motor1.targetPosition()) trackSteps(motor1, left);
		if (right != motor2.targetPosition()) trackSteps(motor2, right);
		lastTrajectoryUpdateUs = now;
	}
	if (finished)
	{
		if (motor1.distanceToGo() || motor2.distanceToGo()) return;
		if (!manualJogPending)
		{
			Serial.print("MOTION ");
			Serial.print(pendingSequence);
			Serial.println(" 100.0");
		}
		stopMotors();
		motionActive = false;
		if (!updateMachinePositionFromSteps())
		{
			sendError(
				pendingSequence,
				manualJogPending
					? "cannot-recover-position-after-jog"
					: "cannot-recover-position-from-step-counts");
			return;
		}
		if (manualJogPending)
		{
			manualJogPending = false;
			reportPosition("JOGGED");
		}
		else
		{
			completeInstruction();
		}
		return;
	}

	const uint32_t nowMs = millis();
	if (!manualJogPending && nowMs - lastProgressReportMs >= 100)
	{
		lastProgressReportMs = nowMs;
		const double percent = 100.0 * elapsedUs / durationUs;
		Serial.print("MOTION ");
		Serial.print(pendingSequence);
		Serial.print(' ');
		Serial.println(percent, 1);
	}
}

void resetProgram()
{
	versionSeen = false;
	dimensionsSeen = false;
	originSeen = false;
	pagePositionSeen = false;
	pageWidth = 0.0;
	pageHeight = 0.0;
	pageOriginX = 0.0;
	pageOriginY = 0.0;
	expectedSequence = 0;
	instructionCount = 0;
	activeSessionId = 0;
	commandActive = false;
	motionActive = false;
	manualJogPending = false;
	waitingForPenSwap = false;
	paused = false;
	pauseRequested = false;
}

bool parseUnsigned(const char* text, uint32_t& value, const char** endText)
{
	if (text == NULL || *text < '0' || *text > '9')
	{
		return false;
	}
	char* end = NULL;
	const unsigned long parsed = strtoul(text, &end, 10);
	if (end == text || parsed > UINT32_MAX)
	{
		return false;
	}
	value = static_cast<uint32_t>(parsed);
	*endText = end;
	return true;
}

bool parseFinitePair(const char* text, double& first, double& second)
{
	const char* cursor = text;
	while (*cursor == ' ' || *cursor == '\t')
	{
		++cursor;
	}

	char* end = NULL;
	first = strtod(cursor, &end);
	if (end == cursor || !std::isfinite(first) ||
		(*end != ' ' && *end != '\t'))
	{
		return false;
	}
	cursor = end;
	while (*cursor == ' ' || *cursor == '\t')
	{
		++cursor;
	}
	if (*cursor == '\0')
	{
		return false;
	}
	second = strtod(cursor, &end);
	if (end == cursor || !std::isfinite(second))
	{
		return false;
	}
	cursor = end;
	while (*cursor == ' ' || *cursor == '\t')
	{
		++cursor;
	}
	return *cursor == '\0';
}

void resetPositionAtOrigin()
{
	motor1.setCurrentPosition(0);
	motor2.setCurrentPosition(0);
	machinePosition = {polargraph_config::kAnchorSpacingMm / 2, polargraph_config::kOriginDepthMm};
	machinePositionValid = true;
}

void reportPosition(const char* prefix)
{
	if (!calibrated)
	{
		Serial.println("UNCALIBRATED");
		return;
	}
	Serial.print(prefix);
	Serial.print(' ');
	Serial.print(machinePosition.x, 3);
	Serial.print(' ');
	Serial.println(machinePosition.y, 3);
}

void beginManualJog()
{
	if (!manualJogPending || motionActive || penServoMoving ||
		static_cast<int32_t>(millis() - servoReadyAtMs) < 0)
	{
		return;
	}

	if (!beginMotion(manualJogTarget, false))
	{
		manualJogPending = false;
		Serial.println("ERROR 0 jog-invalid-kinematics");
		return;
	}
	if (trajectory.durationSeconds() == 0.0)
	{
		manualJogPending = false;
		if (!updateMachinePositionFromSteps())
		{
			Serial.println("ERROR 0 cannot-recover-position-after-jog");
			return;
		}
		reportPosition("JOGGED");
		return;
	}

}

bool parseRuntimeSettings(const char* text, RuntimeSettings& settings)
{
	double values[7];
	const char* cursor = text;
	for (size_t index = 0; index < 7; ++index)
	{
		while (*cursor == ' ' || *cursor == '\t')
		{
			++cursor;
		}
		if (*cursor == '\0')
		{
			return false;
		}
		char* end = NULL;
		values[index] = strtod(cursor, &end);
		if (end == cursor || !std::isfinite(values[index]))
		{
			return false;
		}
		cursor = end;
	}
	while (*cursor == ' ' || *cursor == '\t')
	{
		++cursor;
	}
	if (*cursor != '\0')
	{
		return false;
	}

	if (values[0] < 0.1 ||
		values[1] < 0.1 ||
		values[1] > polargraph_config::kSafetyMaxGondolaAccelerationMmPerSecond2 ||
		values[2] < 0.1 ||
		values[2] > polargraph_config::kSafetyMaxGondolaJerkMmPerSecond3 ||
		values[3] < 0.0 || values[3] > 180.0 ||
		values[4] < 0.0 || values[4] > 180.0 || values[3] == values[4] ||
		values[5] < 20.0 || values[5] > 360.0 ||
		values[6] < 0.0 || values[6] > 3000.0 ||
		std::floor(values[3]) != values[3] ||
		std::floor(values[4]) != values[4] ||
		std::floor(values[6]) != values[6])
	{
		return false;
	}

	settings = {
		values[0],
		values[1],
		values[2],
		static_cast<int>(values[3]),
		static_cast<int>(values[4]),
		values[5],
		static_cast<unsigned long>(values[6])
	};
	return true;
}

void handleMetadata(const aplt::Instruction& instruction, uint32_t sequence)
{
	if (!versionSeen)
	{
		if (instruction.opcode != aplt::Opcode::Version || instruction.first != 1.0)
		{
			sendError(sequence, "expected-version-1.0");
			return;
		}
		versionSeen = true;
	}
	else if (!dimensionsSeen)
	{
		if (instruction.opcode != aplt::Opcode::Dimensions ||
			instruction.first <= 0.0 || instruction.second <= 0.0)
		{
			sendError(sequence, "expected-positive-dimensions");
			return;
		}
		pageWidth = instruction.first;
		pageHeight = instruction.second;
		dimensionsSeen = true;
	}
	else if (!originSeen)
	{
		if (instruction.opcode != aplt::Opcode::Origin)
		{
			sendError(sequence, "expected-canvas-origin");
			return;
		}
		pageOriginX = instruction.first;
		pageOriginY = instruction.second;
		originSeen = true;
	}
	else
	{
		return;
	}

	++expectedSequence;
	Serial.print("ACK ");
	Serial.println(sequence);
}

void handleInstruction(uint32_t sequence, const char* payload)
{
	if (!programActive || paused || commandActive ||
		sequence != expectedSequence || sequence >= instructionCount)
	{
		sendError(sequence, "unexpected-instruction-sequence-or-state");
		return;
	}

	aplt::Instruction instruction;
	char parseError[80];
	if (!aplt::parseInstruction(payload, instruction, parseError, sizeof(parseError)))
	{
		sendError(sequence, parseError);
		return;
	}

	if (!versionSeen || !dimensionsSeen || !originSeen)
	{
		handleMetadata(instruction, sequence);
		return;
	}
	if (instruction.opcode == aplt::Opcode::Version ||
		instruction.opcode == aplt::Opcode::Dimensions ||
		instruction.opcode == aplt::Opcode::Origin)
	{
		sendError(sequence, "metadata-out-of-order-or-command-after-done");
		return;
	}

	if (instruction.opcode == aplt::Opcode::Done)
	{
		if (!pagePositionSeen || sequence != instructionCount - 1)
		{
			sendError(sequence, "done-must-be-last-and-follow-a-goto");
			return;
		}
		pendingInstruction = instruction;
		pendingSequence = sequence;
		commandActive = true;
		writePen(false);
		return;
	}

	if (!pagePositionSeen && instruction.opcode != aplt::Opcode::Goto)
	{
		sendError(sequence, "first-plot-operation-must-be-goto");
		return;
	}

	if (instruction.opcode == aplt::Opcode::Goto ||
		instruction.opcode == aplt::Opcode::Draw)
	{
		if (instruction.first < 0.0 || instruction.second < 0.0 ||
			instruction.first > pageWidth || instruction.second > pageHeight ||
			(instruction.opcode == aplt::Opcode::Draw && !pagePositionSeen))
		{
			sendError(sequence, "point-outside-canvas-or-draw-before-goto");
			return;
		}
		pendingMachineTarget = {
			pageOriginX + instruction.first,
			pageOriginY + instruction.second
		};
		pendingInstruction = instruction;
		pendingSequence = sequence;
		commandActive = true;
		writePen(instruction.opcode == aplt::Opcode::Draw);
		return;
	}

	if (instruction.opcode == aplt::Opcode::PenUp)
	{
		pendingInstruction = instruction;
		pendingSequence = sequence;
		commandActive = true;
		writePen(false);
		return;
	}

	if (instruction.opcode == aplt::Opcode::PenSwap)
	{
		pendingInstruction = instruction;
		pendingSequence = sequence;
		commandActive = true;
		writePen(false);
		return;
	}

	sendError(sequence, "unsupported-plot-instruction");
}

void abortProgram()
{
	stopMotors();
	motionActive = false;
	manualJogPending = false;
	commandActive = false;
	waitingForPenSwap = false;
	programActive = false;
	activeSessionId = 0;
	paused = false;
	pauseRequested = false;
	writePen(false);
	if (!updateMachinePositionFromSteps())
	{
		abortPending = false;
		Serial.println("ERROR 0 cannot-recover-position-after-abort");
		return;
	}
	abortPending = true;
}

void handleHostLine(char* line)
{
	if (strcmp(line, "SET_ORIGIN") == 0)
	{
		if (programActive || commandActive || motionActive || manualJogPending || abortPending)
		{
			Serial.println("ERROR 0 calibration-unavailable-while-busy");
			return;
		}
		resetPositionAtOrigin();
		calibrated = true;
		reportPosition("CALIBRATED");
		return;
	}
	if (strcmp(line, "POSITION") == 0)
	{
		if (programActive || commandActive || motionActive ||
			manualJogPending || abortPending || !machinePositionValid ||
			!updateMachinePositionFromSteps())
		{
			Serial.println("ERROR 0 position-unavailable-while-busy-or-invalid");
			return;
		}
		reportPosition("POSITION");
		return;
	}
	if (strncmp(line, "JOG ", 4) == 0)
	{
		double deltaX;
		double deltaY;
		if (!parseFinitePair(line + 4, deltaX, deltaY))
		{
			Serial.println("ERROR 0 malformed-jog-delta");
			return;
		}
		const double jogDistance = std::hypot(deltaX, deltaY);
		if (programActive || commandActive || motionActive ||
			manualJogPending || abortPending || (calibrated && !machinePositionValid) ||
			jogDistance <= 0.0 || jogDistance > kMaxManualJogDistanceMm)
		{
			Serial.println("ERROR 0 jog-unavailable-or-out-of-range");
			return;
		}
		// Prior to calibration only relative jogging is possible. Linearise
		// each jog at the nominal centre, never report this as a measured pose.
		if (!calibrated) resetPositionAtOrigin();
		manualJogTarget = {
			machinePosition.x - deltaX,
			machinePosition.y - deltaY
		};
		if (calibrated && manualJogTarget.y < polargraph_config::kOriginDepthMm)
		{
			if (manualJogTarget.y < polargraph_config::kOriginDepthMm - 0.1)
			{
				Serial.println("ERROR 0 jog-above-machine-origin");
				return;
			}
			manualJogTarget.y = polargraph_config::kOriginDepthMm;
		}
		manualJogPending = true;
		writePen(false);
		Serial.println("JOGGING");
		return;
	}
	if (strcmp(line, "PING") == 0)
	{
		const char* state;
		if (abortPending)
		{
			state = "ABORTING";
		}
		else if (motionActive || manualJogPending || commandActive)
		{
			state = "BUSY";
		}
		else if (!programActive)
		{
			state = "IDLE";
		}
		else
		{
			state = paused ? "PAUSED" : "READY";
		}
		Serial.print("PONG ");
		Serial.print(state);
		Serial.print(' ');
		Serial.print(expectedSequence);
		Serial.print(' ');
		Serial.println(activeSessionId);
		return;
	}
	if (strcmp(line, "HELLO") == 0)
	{
		Serial.println("READY APLT/3");
		return;
	}
	if (strncmp(line, "ATTACH ", 7) == 0)
	{
		const char* end = NULL;
		uint32_t requestedSession;
		if (!parseUnsigned(line + 7, requestedSession, &end) ||
			*end != '\0' || !programActive ||
			requestedSession != activeSessionId)
		{
			Serial.println("ERROR 0 recovery-session-mismatch");
			return;
		}
		const char* state = paused
			? "PAUSED"
			: (commandActive ? "BUSY" : "READY");
		Serial.print("ATTACHED ");
		Serial.print(state);
		Serial.print(' ');
		Serial.println(expectedSequence);
		if (waitingForPenSwap)
		{
			Serial.print("PEN_SWAP ");
			Serial.print(pendingSequence);
			Serial.print(' ');
			Serial.println(pendingInstruction.label);
		}
		return;
	}
	if (strncmp(line, "CONFIG ", 7) == 0)
	{
		RuntimeSettings parsed;
		if (programActive || commandActive || motionActive ||
			manualJogPending || abortPending ||
			!parseRuntimeSettings(line + 7, parsed))
		{
			Serial.println("ERROR 0 invalid-runtime-configuration");
			return;
		}
		runtimeSettings = parsed;
		writePen(false);
		Serial.println("CONFIGURED");
		return;
	}
	if (strcmp(line, "PAUSE") == 0)
	{
		if (!programActive)
		{
			Serial.println("ERROR 0 no-active-program");
		}
		else if (paused)
		{
			Serial.println("PAUSED");
		}
		else if (commandActive)
		{
			pauseRequested = true;
			Serial.println("PAUSE_PENDING");
		}
		else
		{
			paused = true;
			Serial.println("PAUSED");
		}
		return;
	}
	if (strcmp(line, "RESUME") == 0)
	{
		if (paused)
		{
			paused = false;
			Serial.println("RESUMED");
		}
		return;
	}
	if (strcmp(line, "ABORT") == 0)
	{
		abortProgram();
		return;
	}
	if (strcmp(line, "CONTINUE") == 0)
	{
		if (waitingForPenSwap)
		{
			waitingForPenSwap = false;
			completeInstruction();
		}
		return;
	}
	if (strncmp(line, "START ", 6) == 0)
	{
		if (!calibrated)
		{
			Serial.println("ERROR 0 set-machine-origin-after-reset");
			return;
		}
		if (programActive || commandActive || motionActive ||
			manualJogPending || abortPending || !machinePositionValid)
		{
			Serial.println("ERROR 0 program-active-or-position-unknown");
			return;
		}
		const char* end = NULL;
		uint32_t count;
		if (!parseUnsigned(line + 6, count, &end) || *end != ' ')
		{
			Serial.println("ERROR 0 invalid-instruction-count");
			return;
		}
		while (*end == ' ')
		{
			++end;
		}
		uint32_t sessionId;
		if (!parseUnsigned(end, sessionId, &end) || *end != '\0' ||
			count < 5 || sessionId == 0)
		{
			Serial.println("ERROR 0 invalid-instruction-count-or-session");
			return;
		}
		resetProgram();
		instructionCount = count;
		activeSessionId = sessionId;
		programActive = true;
		Serial.println("STARTED");
		return;
	}
	if (strncmp(line, "CMD ", 4) == 0)
	{
		const char* end = NULL;
		uint32_t sequence;
		if (!parseUnsigned(line + 4, sequence, &end) || *end != ' ')
		{
			Serial.println("ERROR 0 malformed-command-frame");
			return;
		}
		while (*end == ' ')
		{
			++end;
		}
		handleInstruction(sequence, end);
		return;
	}

	Serial.println("ERROR 0 unknown-protocol-command");
}

void serviceSerial()
{
	while (Serial.available() > 0)
	{
		const char value = static_cast<char>(Serial.read());
		if (value == '\n')
		{
			if (serialLineOverflow)
			{
				Serial.println("ERROR 0 protocol-line-too-long");
			}
			else
			{
				serialLine[serialLineLength] = '\0';
				if (serialLineLength > 0 && serialLine[serialLineLength - 1] == '\r')
				{
					serialLine[serialLineLength - 1] = '\0';
				}
				handleHostLine(serialLine);
			}
			serialLineLength = 0;
			serialLineOverflow = false;
		}
		else if (!serialLineOverflow)
		{
			if (serialLineLength + 1 < sizeof(serialLine))
			{
				serialLine[serialLineLength++] = value;
			}
			else
			{
				serialLineOverflow = true;
			}
		}
	}
}

}

void setup()
{
	Serial.begin(115200);

	motor1.setMaxSpeed(std::numeric_limits<float>::max());
	motor1.setMinPulseWidth(3);
	motor2.setMaxSpeed(std::numeric_limits<float>::max());
	motor2.setMinPulseWidth(3);
	motor1.setCurrentPosition(0);
	motor2.setCurrentPosition(0);

	penServo.setPeriodHertz(50);
	penServo.attach(polargraph_config::kPenServoPin, 500, 2500);
	penServo.write(runtimeSettings.penUpAngle);
	penCurrentAngle = runtimeSettings.penUpAngle;
	penTargetAngle = runtimeSettings.penUpAngle;
	servoReadyAtMs = millis() + runtimeSettings.penSettleMs;

	resetPositionAtOrigin();
}

void loop()
{
	serviceSerial();
	updatePenServo();

	if (motionActive)
	{
		updateMotion();
	}
	if (commandActive && !motionActive && !waitingForPenSwap && !paused)
	{
		beginPendingInstruction();
	}
	if (manualJogPending && !motionActive)
	{
		beginManualJog();
	}

	motor1.runSpeedToPosition();
	motor2.runSpeedToPosition();
	if (abortPending && !penServoMoving &&
		static_cast<int32_t>(millis() - servoReadyAtMs) >= 0)
	{
		abortPending = false;
		Serial.println("ABORTED");
	}
}
