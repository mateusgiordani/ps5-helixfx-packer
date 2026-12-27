<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# FGNG conversion helpers

Source: [Swordpdf/ps5-fgng, commit d0417f5](https://github.com/Swordpdf/ps5-fgng/tree/d0417f5a06980b3cebbaa4f03237d4f064930f72/docs/builder).
Both files retain FGNG's GPL-3.0-or-later license.

- `dxbc2glsl.js` is the original JavaScript converter by Swordpdf.
- `graphs.json` retains the DLL and resource checksums, shader format list
  and four compressed text graphs from `lsfg4-data.js`. Keys combine the
  resolution and percentage. Each graph digest covers its gunzipped text.
  FGNG's original graph digests cover their compiled packs, which use a
  different format.

Only the offline Python packer uses these files. It supplies resources from
the owner's verified DLL over stdin and receives generated text over stdout.
No web compiler, WebAssembly, compiled shader or DLL is distributed here.
