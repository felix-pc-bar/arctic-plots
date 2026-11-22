#include <Arduino.h>
#include <WiFi.h>
#include <ESP32Servo.h>

Servo liftServo;

const int SERVO_PIN = 4;

void setup()
{
  liftServo.attach(SERVO_PIN, 1000, 2000);
	Serial.begin(115200);
  
  delay(5000);
}

void loop()
{
  liftServo.write(0);
  delay(1000);

  liftServo.write(180);
  delay(1000);

  liftServo.write(90);
  delay(1000);
}