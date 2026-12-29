// Second thermometer for Openroast: a thermocouple amplifier on an Arduino.
// Sends one temperature in Celsius per line, four times a second, such as
// "Openroast 23.50". A roasting computer finds it by that name.
// Choose "Celsius" in Openroast: Roaster > Second Thermometer.
//
// Wire the amplifier: SCK to pin 13, CS to pin 10, SO/DO to pin 12, and power
// as its board asks for. Uncomment the next line for a MAX31855.
// #define MAX31855

const int SCK_PIN = 13, CS_PIN = 10, SO_PIN = 12;

unsigned long readBits(int count) {
  unsigned long value = 0;
  digitalWrite(CS_PIN, LOW);
  delayMicroseconds(10);
  for (int i = 0; i < count; i++) {
#ifdef MAX31855
    value = (value << 1) | digitalRead(SO_PIN);
    digitalWrite(SCK_PIN, HIGH);
    delayMicroseconds(10);
    digitalWrite(SCK_PIN, LOW);
#else
    digitalWrite(SCK_PIN, HIGH);
    delayMicroseconds(10);
    value = (value << 1) | digitalRead(SO_PIN);
    digitalWrite(SCK_PIN, LOW);
#endif
    delayMicroseconds(10);
  }
  digitalWrite(CS_PIN, HIGH);  // also starts the next measurement
  return value;
}

void setup() {
  pinMode(CS_PIN, OUTPUT);
  digitalWrite(CS_PIN, HIGH);
  pinMode(SCK_PIN, OUTPUT);
  digitalWrite(SCK_PIN, LOW);
  pinMode(SO_PIN, INPUT);
  Serial.begin(115200);
}

void loop() {
  delay(250);
#ifdef MAX31855
  unsigned long raw = readBits(32);
  bool fault = raw & 0x10000UL;
  int quarters = (int)(raw >> 18);          // 14 bits with a sign
  if (quarters & 0x2000) quarters -= 0x4000;
#else
  unsigned long raw = readBits(16);
  bool fault = raw & 0x4;                   // no thermocouple
  int quarters = (raw >> 3) & 0xFFF;
#endif
  if (fault) {
    Serial.println("# Openroast: no thermocouple");
  } else {
    Serial.print("Openroast ");
    Serial.println(quarters * 0.25, 2);
  }
}
