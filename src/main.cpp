#include <Arduino.h>
#include <WiFi.h>
#include <ArduinoOTA.h>

const char* WIFI_SSID = "arctic-plots-setup";
const char* WIFI_PASSWORD = "mearh";

const char* OTA_PASSWORD = "mearh";

void setup()
{
	Serial.begin(115200);
  
  delay(5000);

	// Start WiFi access point
	WiFi.mode(WIFI_AP);
	WiFi.softAP(WIFI_SSID, WIFI_PASSWORD);

	Serial.println();
	Serial.println("WiFi AP started");
	Serial.print("IP address: ");
	Serial.println(WiFi.softAPIP());

	// Configure OTA
	ArduinoOTA.setHostname("Polargraph");
	ArduinoOTA.setPassword(OTA_PASSWORD);

	ArduinoOTA.onStart([]() {
		Serial.println("OTA update started");
	});

	ArduinoOTA.onEnd([]() {
		Serial.println("\nOTA update complete");
	});

	ArduinoOTA.onProgress([](unsigned int progress, unsigned int total) {
		Serial.printf("OTA: %u%%\r", (progress * 100) / total);
	});

	ArduinoOTA.onError([](ota_error_t error) {
		Serial.printf("OTA error: %u\n", error);
	});

	ArduinoOTA.begin();

	Serial.println("OTA ready");
}

void loop()
{
	ArduinoOTA.handle();
}