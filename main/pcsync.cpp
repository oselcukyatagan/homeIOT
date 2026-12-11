#include <WiFiUdp.h>
#include "config.h"
#include "globals.h"

// Receives volume levels from the PC script (pc_sync.py) over UDP.
// Packet format: 2 bytes, 'L' followed by the level (0-255).

static WiFiUDP pcSyncUdp;
static unsigned long lastPacketTime = 0;

void setupPcSync() {
  pcSyncUdp.begin(PC_SYNC_PORT);
}

void handlePcSync() {

  // Drain everything that arrived and keep only the newest level
  int level = -1;
  int size;
  while ((size = pcSyncUdp.parsePacket()) > 0) {
    if (size == 2) {
      uint8_t buf[2];
      pcSyncUdp.read(buf, 2);
      if (buf[0] == 'L') level = buf[1];
    }
  }

  if (!isPcSyncMode) return;

  if (level >= 0) {
    lastPacketTime = millis();
    setLEDs(
      (targetR * level) / 255,
      (targetG * level) / 255,
      (targetB * level) / 255
    );
  } else if (millis() - lastPacketTime > PC_SYNC_TIMEOUT_MS) {
    setLEDs(0, 0, 0);
  }
}
