#include <Arduino.h>
#include <ESP32Servo.h>

#include "PolargraphConfig.h"

namespace
{

constexpr int kServoUpAngle = 20;
constexpr int kServoDownAngle = 80;
constexpr uint32_t kSlewIntervalMs = 8;

Servo servo;
int currentAngle = kServoUpAngle;
int direction = 1;
uint32_t lastStepMs = 0;

void updateServo()
{
	const uint32_t now = millis();
	if (now - lastStepMs < kSlewIntervalMs)
	{
		return;
	}
	lastStepMs = now;
	currentAngle += direction;
	servo.write(currentAngle);
	if (currentAngle == kServoDownAngle || currentAngle == kServoUpAngle)
	{
		direction = -direction;
	}
}

}

void setup()
{
	Serial.begin(115200);
	servo.setPeriodHertz(50);
	servo.attach(polargraph_config::kPenServoPin, 500, 2500);
	servo.write(currentAngle);
	lastStepMs = millis();
	Serial.println("Servo sweep: GPIO 7, continuous 20-to-80-degree motion.");
}

void loop()
{
	updateServo();
}
