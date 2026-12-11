#include <Arduino.h>
#include <AccelStepper.h>

#include <cmath>
#include <limits>

#include "PolargraphConfig.h"
#include "PolargraphKinematics.h"

namespace
{

constexpr int kMotor1StepPin = 6;
constexpr int kMotor1DirectionPin = 5;
constexpr int kMotor2StepPin = 4;
constexpr int kMotor2DirectionPin = 3;
constexpr double kCircleRadiusMm = 2.0;
constexpr uint32_t kCirclePeriodMs = 30000;
constexpr uint32_t kTargetUpdateIntervalMs = 20;
constexpr float kMotorMaxSpeed = 100.0f;
constexpr float kMotorAcceleration = 150.0f;

AccelStepper motor1(AccelStepper::DRIVER, kMotor1StepPin, kMotor1DirectionPin);
AccelStepper motor2(AccelStepper::DRIVER, kMotor2StepPin, kMotor2DirectionPin);
polargraph::PolargraphKinematics kinematics(polargraph_config::kAnchorSpacingMm);
const polargraph::CableLengths startLengths = {
	polargraph_config::kOriginCableMm,
	polargraph_config::kOriginCableMm
};
polargraph::Point startPosition = {0.0, 0.0};
uint32_t circleStartMs = 0;
uint32_t lastTargetUpdateMs = 0;

void haltWithError(const char* message)
{
	Serial.println(message);
	motor1.setSpeed(0.0f);
	motor2.setSpeed(0.0f);
	while (true)
	{
		delay(1000);
	}
}

bool stepTargetForLength(
	double lineLength,
	double initialLength,
	int payoutSign,
	long& target)
{
	const double stepDelta =
		(lineLength - initialLength) *
		polargraph_config::kStepsPerMm *
		polargraph_config::kEffectiveMotorCommandScale *
		payoutSign;

	if (!std::isfinite(stepDelta) ||
		stepDelta > static_cast<double>(std::numeric_limits<long>::max()) ||
		stepDelta < static_cast<double>(std::numeric_limits<long>::min()))
	{
		return false;
	}

	target = static_cast<long>(std::lround(stepDelta));
	return true;
}

void updateCircleTargets(uint32_t now)
{
	const double angle =
		2.0 * 3.14159265358979323846 *
		static_cast<double>(now - circleStartMs) /
		kCirclePeriodMs;
	const polargraph::Point point = {
		startPosition.x + kCircleRadiusMm * std::sin(angle),
		startPosition.y + kCircleRadiusMm * (1.0 - std::cos(angle))
	};

	polargraph::CableLengths lengths;
	if (!kinematics.cableLengthsForPosition(point, lengths) ||
		lengths.left < polargraph_config::kMinCableLengthMm ||
		lengths.right < polargraph_config::kMinCableLengthMm)
	{
		haltWithError("Circle point is outside the configured cable workspace.");
	}

	long leftTarget;
	long rightTarget;
	if (!stepTargetForLength(
			lengths.left,
			startLengths.left,
			polargraph_config::kLeftPayoutStepSign,
			leftTarget) ||
		!stepTargetForLength(
			lengths.right,
			startLengths.right,
			polargraph_config::kRightPayoutStepSign,
			rightTarget))
	{
		haltWithError("Circle target exceeds the supported motor position range.");
	}

	motor1.moveTo(leftTarget);
	motor2.moveTo(rightTarget);
}

}

void setup()
{
	Serial.begin(115200);
	if (kCircleRadiusMm <= 0.0 ||
		kCirclePeriodMs == 0 ||
		kTargetUpdateIntervalMs == 0 ||
		!kinematics.positionFromCableLengths(startLengths, startPosition))
	{
		haltWithError("Invalid polargraph geometry or circle configuration.");
	}

	motor1.setMaxSpeed(kMotorMaxSpeed);
	motor1.setAcceleration(kMotorAcceleration);
	motor1.setMinPulseWidth(3);
	motor2.setMaxSpeed(kMotorMaxSpeed);
	motor2.setAcceleration(kMotorAcceleration);
	motor2.setMinPulseWidth(3);
	motor1.setCurrentPosition(0);
	motor2.setCurrentPosition(0);

	circleStartMs = millis();
	lastTargetUpdateMs = circleStartMs;
	Serial.println("Polargraph circle test ready; starts at the circle's top.");
}

void loop()
{
	const uint32_t now = millis();
	if (now - lastTargetUpdateMs >= kTargetUpdateIntervalMs)
	{
		lastTargetUpdateMs = now;
		updateCircleTargets(now);
	}

	motor1.run();
	motor2.run();
}
