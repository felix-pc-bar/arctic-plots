#include <Arduino.h>
#include <WiFi.h>
#include <ESP32Servo.h>
#include <WebServer.h>
#include <LittleFS.h>

const char* ssid = "arcticplots-setup";
const char* password = "03284155";

WebServer server(80);

File fsUploadFile;

Servo liftServo;

const int SERVO_PIN = 4;

void wifiSetup();

void handleUpload();
void handleUploadCompletion();

bool validateAPLT(); // It's always at /plot.aplt

void setup()
{
  liftServo.attach(SERVO_PIN, 1000, 2000);
	Serial.begin(115200);
  
  delay(5000); // Wait for serial monitor to open
  wifiSetup();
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

wifiSetup() {
  WiFi.mode(WIFI_AP);
  WiFi.softAPConfig(
    IPAddress(192, 168, 4, 1),
    IPAddress(192, 168, 4, 1),
    IPAddress(255, 255, 255, 0)
  );
  WiFi.softAP(ssid, password);

  Serial.println("WiFi Access Point started");
  Serial.print("IP address: ");
  Serial.println(WiFi.softAPIP());
}

bool validateAPLT()
{
  if (!LittleFS.exists("/plot.aplt")) { return false; }
  char line[128];
  int pos = 0;

  while (file.available())
  {
  	char c = file.read();

  	if (c == '\n' || pos >= sizeof(line) - 1)
  	{
  		line[pos] = '\0';
      
  		pos = 0;
  	}
	  else if (c != '\r')
  	{
	  	line[pos++] = c;
  	}
  }
}

void handleUpload()
{
  HTTPUpload& upload = server.upload();

  switch (upload.status)
  {
    case UPLOAD_FILE_START:
    {
      if (LittleFS.exists("/plot.tmp"))
      {
        LittleFS.remove("/plot.tmp");
      }
      fsUploadFile = LittleFS.open("/plot.tmp", "w");
      break;
    }
    case UPLOAD_FILE_WRITE:
    {
      if (fsUploadFile)
      {
        fsUploadFile.write(upload.buf, upload.currentSize);
      }
      break;
    }
    case UPLOAD_FILE_END:
    {
      if (fsUploadFile)
      {
        fsUploadFile.close();
      }
      break;
    }
    case UPLOAD_FILE_ABORTED:
    {
      if (fsUploadFile)
      {
        fsUploadFile.close();
        LittleFS.remove("/plot.tmp");
      }
      break;
    }
  }
}

void handleUploadCompletion()
{
  if (!LittleFS.exists("/plot.tmp"))
  {
    server.send(500, "text/plain", "Upload failed");
    return;
  }
}