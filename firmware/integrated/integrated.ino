// Arduino sketch entry tab.
//
// Arduino vereist dat minstens één .ino-bestand dezelfde naam heeft als de
// sketchmap. De volledige implementatie blijft in
// CameraWebServer_integrated.ino. Deze Arduino-toolchain beschadigt op Windows
// de gegenereerde #line-regels wanneer hij prototypes tussen twee .ino-tabs
// injecteert. Daarom includen we de implementatie hier één keer expliciet;
// de guard in dat bestand schakelt de automatisch aangeplakte tweede kopie uit.

// Deze typen moeten vóór Arduino's automatisch gegenereerde functieprototypes
// bekend zijn. CameraWebServer_integrated.ino include dezelfde headers nogmaals;
// hun include guards maken dat veilig.
#include <Arduino.h>
#include "esp_camera.h"
#include "esp_http_server.h"

static_assert(sizeof(void *) > 0, "Arduino entry tab is active");

#define SAURON_COMPILE_IMPLEMENTATION 1
#include "CameraWebServer_integrated.ino"
#undef SAURON_COMPILE_IMPLEMENTATION
#define SAURON_IMPLEMENTATION_ALREADY_INCLUDED 1
