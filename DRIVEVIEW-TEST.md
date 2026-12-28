# DriveView IHU 3.0 — experimental manual test catalog

No DIM/instrument-cluster map is implemented. This ZIP-only variant uses the existing CPU decoder and normal 30 fps stream, without the vehicle hardware video-plane backend. The CarPlay memory changes remain behind the original exact firmware checks and a deliberate CarPlay request.

This is not a validated vehicle release. The official package and conflict checks passed, but the development PackageID is untested on a unit and the original PartNumber is retained; no VBF is provided. Another running CarPlay/Android Auto app may still contend for the car's own CarPlay state. Do not run them together. Use a bench, or a stationary vehicle only with a recovery plan, never while driving. Do not replace a working app you cannot recover.

Source and GPL notices: [development branch](https://github.com/mikeyboy286/Lysview-IHU30-DIM/tree/ihu30-dim-dev). [Validated build](https://github.com/mikeyboy286/Lysview-IHU30-DIM/actions/runs/52381390918). Catalog discovery is deliberately disabled.
