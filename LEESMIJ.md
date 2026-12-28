# Lysview – IHU 3.0 DIM-ontwikkelpakket

**Niet installeerbaar. Dit is een broncode- en onderzoekspakket, geen VBF.**

## Teruggevonden broncode

`lysview_51a0f07_originele_broncode.zip` is het originele GitHub-archief van commit `51a0f0740367fefa21c5d90060775d64053c028a`, vóór het verwijderen van de DIM-ondersteuning in 2.1.0. Het bevat beide IHU-varianten, de Android Auto+-broncode en hun oorspronkelijke licenties. SHA-256: `DE473B30E83A9B3ED226E184F513B86905BF881EE845EDD153C282ABA7C6DE20`.

Bron: https://github.com/Zephyre195/lysviewv2.0/commit/51a0f0740367fefa21c5d90060775d64053c028a

## Bevindingen uit de daadwerkelijke broncode

| Onderdeel | IHU 3.2 | IHU 3.0 / aandachtspunt |
|---|---|---|
| CarPlay-programma | `view/carplay.c` | `ihu30/view/carplay.c` heeft een eigen firmwareprofiel |
| Tweede CarPlay-videostream | `view/inside.c` en `view/inside.h` | Streamtype 111 naast hoofdstream 110; DLL-functies moeten voor 3.0 worden geverifieerd |
| Controle firmware | `view/map.c` | Controleert specifieke DipoClient.dll-instructies; de 3.2-check mag niet worden omzeild |
| H.264-decodering | `view/map_video.c` | IHU 3.0 heeft één hardwaredecoder; hoofdbeeld gebruikt die, tweede stream bij voorkeur apart op CPU |
| DIM-uitvoer | `view/display.c` (3.2-specifieke display-registers) | `auto/src/clusterout.c` documenteert een afzonderlijke IHU 3.0 GraphicsLib-surface van 640 × 480, met herstel bij fouten |
| DIM-decoder | `view/map.c` | `auto/src/clusterdec.c` biedt een technisch referentiepunt voor CPU-decodering |

De IHU 3.0 en 3.2 gebruiken andere `DiPO.exe`-profielen. Bovendien gaat `inside.c` expliciet uit van de 3.2-versie van `DipoClient.dll`, met hardgecodeerde adressen voor functies, objectvelden en woordenboeken. Alleen de processorinstelling wijzigen is onvoldoende. De `clusterout.c`-implementatie is in dit archief een experimentele Android Auto+-implementatie, niet een gevalideerde CarPlay-port.

## Benodigde vervolgstap

Van een eigen, geautoriseerde IHU 3.0-back-up zijn `DiPO.exe` en vooral `DipoClient.dll` gewenst. Voor controle van de DIM-uitvoer zijn ook de versie van `GraphicsLib.dll`, het DIM-type (8 of 12,3 inch), Volvo-model en bouwjaar van belang. Deel geen volledige firmwareback-up met persoonlijke gegevens als de twee losse bestanden volstaan. Verstuur geen sleutels of certificaten.

`Controle-IHU.ps1` leest uitsluitend lokaal gekozen PE-bestanden en schrijft hun metadata naar de console als JSON. Het programma verandert geen firmware, maakt geen verbinding met een auto en schrijft geen bestand weg. De offline checksum is slechts indicatief: de originele Lysview-controle leest de geladen programmageheugenbytes en niet het bestand op schijf.

Voorbeeld vanaf PowerShell, vanuit de uitgepakte ontwikkelmap:

```powershell
.\Controle-IHU.ps1 -Folder 'C:\pad\naar\eigen\firmwarebestanden'
```

Voor de concrete port moeten eerst de 3.0-symbolen en objectlayouts met de eigen firmware worden vastgesteld. Daarna moet de tweede stream een afzonderlijke decoder krijgen, en de DIM-aansturing moet de juiste 3.0-interface gebruiken. Eventuele combinatie met GPLv3-onderdelen vereist afzonderlijke beoordeling van de GPLv2- en GPLv3-licenties; het archief is hier ongewijzigd.

## Validatie voordat een VBF in beeld komt

1. Onafhankelijke tweede stream en afhandeling van reconnects aantonen op de ontwikkelomgeving.
2. De 3.0-checksums en correcte interfaces verifiëren; onbekende firmware moet zonder wijzigingen worden geweigerd.
3. Beeldverlies, decoder-overbelasting en terugkeer naar originele weergave testen op een losse IHU/DIM-testopstelling, niet in het verkeer.
4. Pas na succesvolle tests en een bewezen herstelmogelijkheid kan een experimenteel installatiepakket worden overwogen. De bestaande beta waarschuwt al voor mogelijke cameraconflicten; ook snelheidsweergave en waarschuwingen moeten ongewijzigd blijven werken.

Er is in dit pakket nog geen werkende IHU 3.0 CarPlay-DIM-port of installeerbaar VBF-bestand. De oorspronkelijke broncode is wel volledig teruggevonden.
