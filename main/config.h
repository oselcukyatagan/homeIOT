#ifndef CONFIG_H
#define CONFIG_H

#include "secrets.h"

// ================= PIN CONFIGURATION =================
#define RELAY_DIR   18 
#define RELAY_PWR   17

#define PIN_RED     4
#define PIN_GREEN   5 
#define PIN_BLUE    6 

#define PIN_MIC     9


// ================= TIMING =================
#define TOTAL_TRAVEL_TIME 18500 

// ================= AUDIO DSP CONFIG =================
#define MIC_GAIN        320.0 
#define LPF_ALPHA       0.2 
#define NOISE_GATE      30

// ================= PC SYNC =================
#define PC_SYNC_PORT        4210   // UDP port the PC script sends levels to
#define PC_SYNC_TIMEOUT_MS  2000   // LEDs go dark after this long without data

#define WDT_TIMEOUT 60
#define WIFI_RECONNECT_INTERVAL 5000

#endif