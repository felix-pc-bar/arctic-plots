#include <Arduino.h>
#include <AccelStepper.h>

#include "PolargraphConfig.h"

namespace
{

constexpr int kMotor1StepPin = 6;
constexpr int kMotor1DirectionPin = 5;
constexpr double kMotorMaxSpeed = 400.0;
constexpr double kMotorAcceleration = 300.0;
constexpr long kHalfRevolutionStepCommands = static_cast<long>(
	polargraph_config::kFullStepsPerRevolution *
	polargraph_config::kMicrostepsPerFullStep *
	polargraph_config::kMotorCommandScale / 2.0);

AccelStepper motor1(
	AccelStepper::DRIVER,
	kMotor1StepPin,
	kMotor1DirectionPin);
bool rotationComplete = false;

}

void setup()
{
	Serial.begin(115200);
	motor1.setMaxSpeed(kMotorMaxSpeed);
	motor1.setAcceleration(kMotorAcceleration);
	motor1.setMinPulseWidth(3);
	motor1.setCurrentPosition(0);

	Serial.println("Motor 1 half-revolution test");
	Serial.print("Commanded step pulses: ");
	Serial.println(kHalfRevolutionStepCommands);
	Serial.println("Starting in 3 seconds; support or disconnect the gondola load.");
	delay(3000);
	motor1.moveTo(kHalfRevolutionStepCommands);
}

void loop()
{
	if (rotationComplete)
	{
		return;
	}

	motor1.run();
	if (motor1.distanceToGo() == 0)
	{
		rotationComplete = true;
		Serial.print("Test complete; emitted step commands: ");
		Serial.println(motor1.currentPosition());
	}
}
