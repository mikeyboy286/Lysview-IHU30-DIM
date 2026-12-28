# DriveView DIM (IHU 3.0) – development only

Independent, noncommercial experimental derivative of Lysview by kaamo5 and
Zephyre195. The original source and copyright notices are retained.

**Not a release. The DIM map has not been implemented on the vehicle or validated.**
Do not install this branch or launch it next to Lysview. The Homebrew catalog
is deliberately empty while the native port is incomplete.

Development identity:
- App name: DriveView DIM
- Candidate PackageID: 0x4F49D130 (private development; collision check required before release)
- Executables: DriveViewDIM.exe and DriveViewWeb.exe
- Data: the new package's own data directory, separate from 0x4F4900B9
- USB export: driveview-dim (existing original Lysview still uses lysview)
- Own browser shared-memory name and firewall namespace
- Shared Volvo CarPlay state/decoder resources remain shared, including the
  upstream decoder recovery marker. Never start the two apps together.

The build is not validated with a native IHU 3.0 toolchain. The old part number
is preserved until the Homebrew packaging requirements are checked. Do not
publish an installable package before hardware validation, conflict checks and
license review. Use the existing Lysview's log export for diagnosis.

## Upstream documentation (historical, not installation instructions for DriveView DIM)

# Lysview for the IHU 3.0

CarPlay in full view on the older head unit, the **IHU 3.0**: 748 × 856 pixels instead of the car's own 748 × 480. Beside it a home screen with a
car, News, Wikipedia, a Browser and Lights off. By **[kaamo5](https://github.com/kaamo5/lysviewv2.0)**, who adapted Lysview to this unit.

For an IHU 3.2 there are [Lysview](../README.md) and [Lysview CarPlay](../carplay/README.md). Those do not run on a 3.0: its processor is another one.

> [!WARNING]
> **0.2.0-beta is not properly tested yet. Try it parked first.** The car's hardware decoder has run in one car for a quarter of an hour. How CarPlay comes back after
> the reversing camera, 60 pictures a second and the finer picture have only run in an emulator. The camera uses the same layer of the screen: put the car in reverse with
> CarPlay on the screen, and once more while CarPlay starts. **If the camera is late or covered, do not use the app while driving.**

It has no Android Auto, driver display, weather, fuel prices or car data. YouTube is on the home screen but cannot be opened.

## Using it

1. Open Lysview and tap **Open full view**, then **CarPlay full view**.
2. If the iPhone was connected before Lysview started, CarPlay opens small. Unplug the iPhone and connect it again.
3. The car's home button leaves it. Use CarPlay only in Lysview while Lysview runs.

**Your own car on the home screen**: save its picture as `car.png` (at most 8 MB and 4 million points) in a folder `lysview` on a USB stick, and plug it in while Lysview is open.

**Settings**: *60 pictures a second* instead of 30, or a *Finer picture* of 940 × 1080. One of the two, from the next time the iPhone is connected. Neither has been tried in a car.
If the car's decoder does not take the picture, Lysview goes on with the processor.

Lysview for the 3.0 keeps the logs of its last runs on the head unit. It copies them to a USB stick only if that has a folder `lysview`, and sends them nowhere.

## Good to know

* It has the same app number as the Lysview in kaamo5's own repository. A car has one of the two, and Homebrew may offer one as an update of the other.
* `python build.py ihu30` in the folder above makes the package, `python build.py ihu30 usb AA` a file for a USB stick too.
* The package in [../packages](../packages) is the one that kaamo5 published. The code here is the code of that package, and builds the same programs.
* The emulator tests are in [kaamo5's repository](https://github.com/kaamo5/lysviewv2.0/tree/main/tests).
* `view/`, `web/` and `h264/` are for the 3.0 only. FFmpeg, the build tools and `stb` are shared with the other apps.

Licence and credits: [NOTICE.txt](NOTICE.txt).
