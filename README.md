<sub>Companion BYOF pack generator for <a href="https://github.com/mateusgiordani/ps5-helixfx">ps5-helixfx</a> (fork of <a href="https://github.com/windystrife/ps5-vicefx">windystrife/ps5-vicefx</a>).<br>Independent community project with no affiliation with or endorsement by NVIDIA, AMD, or Sony. Zero proprietary weights, shaders, or DLLs are distributed (strict BYOF). All trademarks belong to their respective owners.</sub>

# ps5-helixfx-packer

Standalone open-source (GPL-3.0) BYOF (Bring Your Own File) pack generator and verifier for **[ps5-helixfx](https://github.com/mateusgiordani/ps5-helixfx)**.

Use these scripts locally on your PC to pack and validate your own model files into the external PS5 bundle formats read from `/data/helixsr/` and `/data/ps5-lsfg/`:
- **HelixSR Model E (`HXPS5B01`)** — 6 resolution pairs, Wave32 + SPIR-V 1.6 Nontemporal (`NT16`)
- **HelixSR Model K (`HXPS5K01`)** — Wave32 + optional `--ro-weights` (scalar-cached binding 14, `-5.58%` bit-exact, requires HelixFX v1.4.1+) validated against `spirv-val`
- **FSR4 External (`F4PS5B01`)** — `fsr4-f8-lite.f4bin` and `fsr4-f8-full.f4bin`
- **Lossless Scaling Frame Gen (`HXLSFG01`)** — `/data/ps5-lsfg/lsfg.pack` built offline from your own legally owned Steam `Lossless.dll` (LSFG 3.1/3.2 native SPIR-V, zero `Lossless.dll` or `vkd3d-shader` on PS5)

> **Never distribute generated `.hxbin`, `.f4bin`, `.pack`, `helixsr.dll`, NVIDIA DLSS DLLs, or `Lossless.dll`.** Keep all input and output files local and private.

---

## Repository Layout

| Path | Purpose |
|---|---|
| `include/` | Shared C++ bundle ABI headers (`hx_bundle.h`, `hxk_bundle.h`, `wave_guard.h`) |
| `model_e/` | Model E Windows Vulkan capture (`reference.cpp`), compaction, `HXPS5B01` packer, Wave32 + NT16 generator, C++ + `spirv-val` verifier, and unit tests |
| `model_k/` | Model K `HXPS5K01` packer/verifier (`pack_hxkbin.py`), read-only scalar-cache weight splitter (`ro_weights.py` + `test_ro_weights.py`), and optional host replay (`replay_hxkbin.py`) |
| `fsr4/` | External `F4PS5B01` extractor (`f8_tables.py`) and optional experimental NT helper (`patch_f4_nt.py`) |
| `lsfg/` | Lossless Scaling `HXLSFG01` BYOF `.pack` builder/inspector (`pack_lsfg.py` + `test_pack_lsfg.py`) |

---

## 1. HelixSR Model E (`.hxbin`, Wave32 + NT16)

### Prerequisites (Windows + WSL)
- Python 3.10+, MinGW-w64 `g++` (64-bit), Vulkan headers (`vulkan/vulkan.h`), public NGX headers (`nvsdk_ngx_vk.h`), and your own locally built HelixSR 3.4.1 `--vulkan` `helixsr.dll`.
- `spirv-val` (for full SPIR-V 1.3/1.6 verification).

### Step A — Build the Vulkan capture helper (`capture.exe`)
```powershell
$vk  = 'C:\SDK\Vulkan\Include'
$ngx = 'C:\SDK\NGX\include'
New-Item -ItemType Directory -Force out | Out-Null

g++ -std=c++17 -O2 -I include -I $vk -I $ngx model_e/reference.cpp "$env:SystemRoot\System32\vulkan-1.dll" -o out/capture.exe
```

### Step B — Pack Wave32 + NT16 for all 6 resolution pairs
```powershell
# 1) Generate all 6 Wave32 packs -> out/model-e-default/model-e-w32-*.hxbin
python -B model_e/pack_wave32.py --dll <path-to-your-helixsr.dll> --capture-exe out/capture.exe --profile all -o out/model-e-default

# 2) Derive NT16 (SPIR-V 1.6 Nontemporal) output variants -> out/model-e-nt16/model-e-w32-*.hxbin
python -B model_e/pack_wave32.py --nt16 --profile all --src-dir out/model-e-default --nt16-dir out/model-e-nt16
```

### Step C — Verify Model E packs
```powershell
python -B model_e/test_nt16_all.py
python -B model_e/pack_hxbin.py --verify out/model-e-nt16/model-e-w32-1280x720-2560x1440.hxbin
```

```bash
# Full C++ parser + spirv-val verification (WSL / Linux)
python3 -B model_e/verify_wave_default.py \
  --legacy-dir <dir-with-6-wave64-packs> \
  --w32-dir out/model-e-default \
  --nt16-dir out/model-e-nt16 \
  --validator spirv-val
```

---

## 2. HelixSR Model K (`HXPS5K01`, Wave32 + `--ro-weights`)

From your local `k_frame_prep` recordings (`frame-<in_h>-<out_h>/`) and extracted Preset K SPIR-V kernels:

```bash
# Recommended for HelixFX v1.4.1+: Wave32 + read-only scalar-cached weights (binding 14, -5.58% bit-exact)
python3 -B model_k/pack_hxkbin.py <recordings-dir> <kernels-dir> out/model-k-ps5 --all --wave32 --ro-weights --validator spirv-val

# Legacy Wave32 pack (compatible with HelixFX v1.3.x / v1.4.0)
python3 -B model_k/pack_hxkbin.py <recordings-dir> <kernels-dir> out/model-k-ps5 --all --wave32 --validator spirv-val

# Verify a generated HXPS5K01 bundle
python3 -B model_k/pack_hxkbin.py --verify out/model-k-ps5/model-k-w32-1280x720-2560x1440.hxbin
python3 -B model_k/pack_hxkbin.py --verify out/model-k-ps5/model-k-w32-1280x720-3840x2160.hxbin

# Run self-contained unit tests (no proprietary files needed)
python3 -m unittest discover -s model_k -p "test_*.py" -v
```

---

## 3. FSR4 External Packs (`F4PS5B01`, `.f4bin`)

Extract `fsr4-f8-lite.f4bin` and `fsr4-f8-full.f4bin` from your own local `vicefx-f8.elf`:

```bash
python3 -B fsr4/f8_tables.py --f8-elf <path-to-your-vicefx-f8.elf> -o out/fsr4
```

---

## 4. Lossless Scaling Frame Gen (`HXLSFG01`, `lsfg.pack`)

Build a private `HXLSFG01` Performance shader pack offline from your own legally owned Steam `Lossless.dll` (LSFG 3.1 / 3.2 builds carrying native Vulkan SPIR-V resources):

```bash
# Pack 25 validated Performance SPIR-V shaders -> out/lsfg/lsfg.pack
python3 -B lsfg/pack_lsfg.py --dll <path-to-your-Lossless.dll> --ls-version 3.1 --out out/lsfg/lsfg.pack

# Inspect & verify CRC32 + SHA-256 + spirv-val on an existing pack
python3 -B lsfg/pack_lsfg.py --inspect out/lsfg/lsfg.pack

# Run self-contained unit tests (no proprietary DLL needed)
python3 -m unittest discover -s lsfg -p "test_*.py" -v
```

> **Note:** Lossless Scaling 3.3.0.0+ (LSFG 4.0) uses DXBC resources (`401..432`) and is being investigated for a future `HXLSFG01` update.

---

## 5. Copy to PS5 (`/data/helixsr/` & `/data/ps5-lsfg/`)

Copy generated `.hxbin` and `.f4bin` files to `/data/helixsr/` and `lsfg.pack` to `/data/ps5-lsfg/lsfg.pack` on your PS5 (see **[BYOF-GUIDE.md](https://github.com/mateusgiordani/ps5-helixfx/blob/main/docs/BYOF-GUIDE.md)** in `ps5-helixfx` for the full filename table and shader-cache notes).

## Related Links

- **[ps5-helixfx](https://github.com/mateusgiordani/ps5-helixfx)** — PS5 BYOF payload runtime (Model E, Model K, FSR4, and built-in sandbox `nullfs` self-mount)
- **[helixsr-ps5-showcase](https://github.com/mateusgiordani/helixsr-ps5-showcase)** — PS5 visual comparisons, zoomed crops, and benchmark results
- **[windystrife/ps5-vicefx](https://github.com/windystrife/ps5-vicefx)** — upstream ViceFX project

## License

**GPL-3.0-only** — see [LICENSE](LICENSE).
