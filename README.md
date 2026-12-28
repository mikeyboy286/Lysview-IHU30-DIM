Put the folder `Lysview` that this makes onto a USB stick, and the stick into the car while Lysview is open and CarPlay is not.

### Good to know

* **Use CarPlay only in Lysview while Lysview runs.** The car's own CarPlay view can stay black meanwhile.
* The larger size is only in the head unit's memory. No file or setting of the car is changed, and a restart of the head unit
  without Lysview brings back the car's own size.
* If the head unit goes down within a minute of Lysview's start, the next start leaves the size alone. A tap on the CarPlay tile
  sets it again.
* The reversing camera, calls and messages of the car come first. Full view and CarPlay come back after them by themselves.
* The car starts the app that was open last, about a minute after it is switched on. Lysview then goes to full view, and opens CarPlay if it was open when the car was left. The car may refuse this.
* The browser uses the web engine that is in the car already, from 2013. Simple pages work best, and it plays no video. It gets no
  security updates: **do not log in, bank or pay with it.** It keeps no cookies and no history.
* Lysview keeps no log.
* You are responsible for driving safely and for the law where you drive.

## How it works

The car's own program `DiPO.exe` talks to the iPhone, and still does. Lysview ([view/carplay.c](view/carplay.c)) writes a larger
picture size into that program's memory, tells it that CarPlay is on the screen, reads the H.264 stream along with the car's own
player, and shows it through a decoder of its own. Before it writes anything, it compares the running program with the one it was
made for by a checksum. All of it is in memory, and a restart of the head unit removes it. The browser ([web/main.cpp](web/main.cpp)) is a program of its own, so a page that ends it does not end
CarPlay. So is Android Auto ([auto/](auto/README.md)).

## Licence

* The app is under the [GPL 2.0](LICENSE). See [NOTICE.txt](NOTICE.txt).
* Lysview for the IHU 3.0, in `ihu30/`, is under the GPL 2.0 too, and its layer for FFmpeg's decoder, `ihu30/h264/`, under the LGPL 2.1 or later. See [ihu30/NOTICE.txt](ihu30/NOTICE.txt).
* Android Auto, everything in `auto/`, is a program of its own under the [GPL 3.0](auto/LICENSE). It includes [BearSSL](auto/third_party/bearssl/LICENSE.txt) (MIT) and FFmpeg's
  H.264 decoder ([LGPL 2.1 or later](auto/third_party/ffmpeg/COPYING.LGPLv2.1)): see [auto/THIRD-PARTY.md](auto/THIRD-PARTY.md).
* The build tools in `ihu/` are by aaayd, from [SPAppstore](https://github.com/aaayd/SPAppstore), under the
  [PolyForm Noncommercial License 1.0.0](ihu/LICENSE.md): any noncommercial use is allowed, selling is not.
* `ihu/openihu/` is from the OpenIHU SDK, under the [MIT licence](ihu/openihu/LICENSE).
* `web/stb/` is in the public domain. The list of certificate authorities in the package is Mozilla's, under the
  [MPL 2.0](https://mozilla.org/MPL/2.0/).

## Credits

**Thank you** for your work and for sharing it:

* **aaayd** ([SPAppstore](https://github.com/aaayd/SPAppstore), SensusAuto and SensusMirror), and everybody who worked on
  **[Android Auto+](https://github.com/aaayd/SPAppstore-Repo)**, among them **Joker** and **AYastrebov**
* **nis057489** ([CarPlay Core](https://github.com/nis057489/Sensus-CarPlay-Core)): 60 pictures a second, drawn as they arrive
* **kaamo5** ([lysviewv2.0](https://github.com/kaamo5/lysviewv2.0)): Lysview for the IHU 3.0. In it, **mazzarin** showed CarPlay on that unit's hardware decoder, and **Salru13** and **KxP**
  wrote the code that drives it
* **mrmees** ([OpenAuto Prodigy](https://github.com/mrmees/openauto-prodigy) and [open-android-auto](https://github.com/mrmees/open-android-auto)) and **opencardev**
  ([aasdk](https://github.com/opencardev/aasdk)), on whose work Android Auto+ is built
* **Thomas Pornin** ([BearSSL](https://bearssl.org)) and the [FFmpeg](https://ffmpeg.org) developers
* [OpenIHU](https://github.com/x119/OpenIHU)
* **[Open-Meteo](https://open-meteo.com)**, whose weather this is (CC BY 4.0)
* **Saki** ([sensus-capture](https://github.com/sls13n/sensus-capture))
* **madboydwg** ([vbf-usb-pack](https://github.com/madboydwg/vbf-usb-pack))
* **Sean Barrett** and others ([stb_image](https://github.com/nothings/stb))

Lysview is an independent project. It is not part of, affiliated with or endorsed by any of them, Volvo Cars, Apple or Google. "Android Auto" is a trademark of Google, "CarPlay" one of Apple.
