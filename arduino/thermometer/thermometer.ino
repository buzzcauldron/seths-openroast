// Second thermometer for Openroast: one or two thermocouple amplifiers on an
// Arduino. Sends Celsius four times a second, such as "Openroast 210.25", or
// with two probes "Openroast 210.25 245.50": beans first, then air. A roasting
// computer finds it by that name.
// Choose "Celsius" in Openroast: Roaster > Second Thermometer.
//
// Wire each amplifier: SCK to pin 13, SO/DO to pin 12, and power as its board
// asks for. CS of the one for the beans to pin 9, CS of the other to pin 10.
// The second can be left out, or be on an Arduino of its own, also on pin 10.
// Uncomment the next line for MAX31855 boards.
// #define MAX31855

const int SCK_PIN = 13, SO_PIN = 12;
const int BEANS_CS = 9, AIR_CS = 10;

unsigned long readBits(int cs, int count) {
  unsigned long value = 0;
  digitalWrite(cs, LOW);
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
  digitalWrite(cs, HIGH);  // also starts the next measurement
  return value;
}

// Celsius, or 0 without an amplifier or a probe. Openroast ignores 0.
float celsius(int cs) {
#ifdef MAX31855
  unsigned long raw = readBits(cs, 32);
  if (raw & 0x10000UL) return 0;
  int quarters = (int)(raw >> 18);          // 14 bits with a sign
  if (quarters & 0x2000) quarters -= 0x4000;
#else
  unsigned long raw = readBits(cs, 16);
  if (raw & 0x8006UL) return 0;             // no probe, or not a MAX6675
  int quarters = (raw >> 3) & 0xFFF;
#endif
  return quarters * 0.25;
}

void setup() {
  pinMode(BEANS_CS, OUTPUT);
  digitalWrite(BEANS_CS, HIGH);
  pinMode(AIR_CS, OUTPUT);
  digitalWrite(AIR_CS, HIGH);
  pinMode(SCK_PIN, OUTPUT);
  digitalWrite(SCK_PIN, LOW);
  pinMode(SO_PIN, INPUT_PULLUP);  // reads as "no probe" if nothing answers
  Serial.begin(115200);
}

void loop() {
  delay(250);
  float beans = celsius(BEANS_CS), air = celsius(AIR_CS);
  if (beans == 0 && air == 0) {
    Serial.println("# Openroast: no thermocouple");
    return;
  }
  // The first place is always that of the beans, also without a reading.
  Serial.print("Openroast ");
  Serial.print(beans, 2);
  if (air != 0) {
    Serial.print(" ");
    Serial.print(air, 2);
  }
  Serial.println();
}
