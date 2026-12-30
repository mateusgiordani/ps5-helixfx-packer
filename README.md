<sub>Companion BYOF pack generator for <a href="https://github.com/mateusgiordani/ps5-helixfx">ps5-helixfx</a> (fork of <a href="https://github.com/windystrife/ps5-vicefx">windystrife/ps5-vicefx</a>).<br>Independent community project with no affiliation with or endorsement by NVIDIA, AMD, or Sony. Zero proprietary weights, shaders, or DLLs are distributed (strict BYOF). All trademarks belong to their respective owners.</sub>

# ps5-helixfx-packer

## HelixFX v1.4.8 pack selection

For **HELIXSR E FAST**, install the existing Wave32 NT16 Model E pack that outputs **2560x1440**, even for 4K. Match the input to your render size (720p, 1080p or 1440p). For example, 1080p to 4K uses `/data/helixsr/model-e-w32-1920x1080-2560x1440.hxbin`. At 1440p output, FAST skips the finish. Direct HELIXSR E still uses the pack matching the final output.

At 4K, E FAST defaults to Catmull-Rom and K Hybrid defaults to Lanczos2-AR. Select EASU explicitly to keep the old K Hybrid look. Optional LS1 uses your own `/data/ps5-lsfg/ls1.pack` and adds 42.2 MiB. If LS1 is unavailable, FAST falls back to Catmull-Rom and K Hybrid to EASU. Generate packs locally on your PC and transfer only the packs.

Standalone open-source (GPL-3.0-only) BYOF (Bring Your Own File) pack generator and verifier for **[ps5-helixfx](https://github.com/mateusgiordani/ps5-helixfx)** — specialized for the **Base PS5 (`CFI-1014A`, AMD Oberon GFX1013)**, profiled and validated across both a real Base PS5 and an **AMD BC-250** (shared Oberon GFX1013 silicon).

Use these scripts locally on your PC to pack and validate your own model files into the external PS5 bundle formats read from `/data/helixsr/` and `/data/ps5-lsfg/`:
- **HelixSR Model E (`HXPS5B01`)** — 6 resolution pairs, Wave32 + SPIR-V 1.6 Nontemporal (`NT16`)
- **HelixSR Model K (`HXPS5K01`)** — Wave32 + optional `--ro-weights` (scalar-cached binding 14, `-5.58%` bit-exact, requires HelixFX v1.4.1+) validated against `spirv-val`
- **FSR4 External (`F4PS5B01`)** — `fsr4-f8-lite.f4bin` and `fsr4-f8-full.f4bin`
- **Lossless Scaling Frame Gen & LS1 (`HXLSFG01` / `HXLS1001`)** — `/data/ps5-lsfg/lsfg.pack` (LSFG 3.1), `/data/ps5-lsfg/lsfg4.pack` (LSFG 4.0 from Steam 3.3.0.0), and `/data/ps5-lsfg/ls1.pack` (LS1 Performance sharpness 0–4) built offline from your own legally owned Steam Lossless Scaling DLL (zero Lossless Scaling DLL, DXBC, or `vkd3d-shader` on PS5)

> **Never distribute generated `.hxbin`, `.f4bin`, `.pack`, `helixsr.dll`, NVIDIA DLSS DLLs, or Lossless Scaling DLL.** Keep all input and output files local and private.

---

## Repository Layout

| Path | Purpose |
|---|---|
| `include/` | Shared C++ bundle ABI headers (`hx_bundle.h`, `hxk_bundle.h`, `wave_guard.h`) |
| `model_e/` | Model E Windows Vulkan capture (`reference.cpp`), compaction, `HXPS5B01` packer, Wave32 + NT16 generator, C++ + `spirv-val` verifier, and unit tests |
| `model_k/` | Model K `HXPS5K01` packer/verifier (`pack_hxkbin.py`), read-only scalar-cache weight splitter (`ro_weights.py` + `test_ro_weights.py`), and optional host replay (`replay_hxkbin.py`) |
| `fsr4/` | External `F4PS5B01` extractor (`f8_tables.py`) and optional experimental NT helper (`patch_f4_nt.py`) |
| `lsfg/` | Lossless Scaling BYOF packers & inspectors: `pack_lsfg.py` (`lsfg.pack` LSFG 3.1), `pack_lsfg4.py` (`lsfg4.pack` LSFG 4.0), `pack_ls1.py` (`ls1.pack` LS1 Performance) + `lsfg4_data/` (GPL-3.0) + unit tests |

---

## 1. HelixSR Model E (`.hxbin`, Wave32 + NT16)

### Prerequisites (Windows + WSL)
- Python 3.10+, MinGW-w64 `g++` (64-bit), Vulkan headers (`vulkan/vulkan.h`), public NGX headers (`nvsdk_ngx_vk.h`), and your own locally built HelixSR 3.4.1 `--vulkan` `helixsr.dll`.
- WSL/Linux with C++17 `g++` and `spirv-val` for the full verifier. Keep MinGW runtime DLLs on the Windows PATH during capture.

### Step A — Build the Vulkan capture helper (`capture.exe`)
```powershell
$vk  = 'C:\SDK\Vulkan\Include'
$ngx = 'C:\SDK\NGX\include'
New-Item -ItemType Directory -Force out | Out-Null

g++ -std=c++17 -O2 -I include -I $vk -I $ngx model_e/reference.cpp "$env:SystemRoot\System32\vulkan-1.dll" -o out/capture.exe
```

### Step B — Pack Wave32 + NT16 for all 6 resolution pairs
```powershell
$dll = 'C:\SDK\HelixSR\helixsr.dll'  # Adjust to your local build.
# Generate the six legacy controls for Step C
python -B model_e/from_dll.py $dll --capture-exe out/capture.exe --profile all -o out/byof-six

# 1) Generate all 6 Wave32 packs -> out/model-e-default/model-e-w32-*.hxbin
python -B model_e/pack_wave32.py --dll $dll --capture-exe out/capture.exe --profile all -o out/model-e-default

# 2) Derive NT16 (SPIR-V 1.6 Nontemporal) output variants -> out/model-e-nt16/model-e-w32-*.hxbin
python -B model_e/pack_wave32.py --nt16 --profile all --src-dir out/model-e-default --nt16-dir out/model-e-nt16
```

### Step C — Verify Model E packs
```powershell
$env:HELIXFX_W32_DIR = "out/model-e-default"
python -B model_e/test_nt16_all.py
python -B model_e/pack_hxbin.py --verify out/model-e-nt16/model-e-w32-1280x720-2560x1440.hxbin
```

```bash
# Full C++ parser + spirv-val verification (WSL / Linux)
python3 -B model_e/verify_wave_default.py \
  --legacy-dir out/byof-six \
  --w32-dir out/model-e-default \
  --nt16-dir out/model-e-nt16 \
  --validator spirv-val
```

---

## 2. HelixSR Model K (`HXPS5K01`, Wave32 + `--ro-weights`)

For K Hybrid at 1080p render resolution, record `frame-1080-1440/` and install `model-k-w32-1920x1080-2560x1440.hxbin` even for 4K output. The spatial finish scales the 1440p intermediate to 4K. Both variants use the same filenames, so keep their output directories separate.

From your local `k_frame_prep` recordings (`frame-<in_h>-<out_h>/`) and extracted Preset K SPIR-V kernels:

```bash
# Recommended for HelixFX v1.4.1+: Wave32 + read-only scalar-cached weights (binding 14, -5.58% bit-exact)
python3 -B model_k/pack_hxkbin.py <recordings-dir> <kernels-dir> out/model-k-ps5-ro --all --wave32 --ro-weights --validator spirv-val

# Legacy Wave32 pack (compatible with HelixFX v1.3.x / v1.4.0)
python3 -B model_k/pack_hxkbin.py <recordings-dir> <kernels-dir> out/model-k-ps5-legacy --all --wave32 --validator spirv-val

# Verify a generated HXPS5K01 bundle
python3 -B model_k/pack_hxkbin.py --verify out/model-k-ps5-ro/model-k-w32-1280x720-2560x1440.hxbin
python3 -B model_k/pack_hxkbin.py --verify out/model-k-ps5-ro/model-k-w32-1280x720-3840x2160.hxbin

# Experimental opt-in for scratch and history stores. Final color stays unchanged.
# Requires a loader supporting HXK_NT_STACK (0x20). Cannot be combined with --nt.
python3 -B model_k/pack_hxkbin.py <recording> <kernels-dir> out/stack.hxbin --wave32 --ro-weights --nt-stack

# Run self-contained unit tests (no proprietary files needed)
python3 -m unittest discover -s model_k -p "test_*.py" -v
```

---

## 3. FSR4 External Packs (`F4PS5B01`, `.f4bin`)

Extract `fsr4-f8-lite.f4bin` and `fsr4-f8-full.f4bin` from your own local `vicefx-f8.elf`:

```bash
python3 -B fsr4/f8_tables.py --f8-elf <path-to-your-vicefx-f8.elf> -o out/fsr4
python3 -m unittest discover -s fsr4 -p "test_*.py" -v
```

---

## 4. Lossless Scaling BYOF Packs (`lsfg.pack`, `lsfg4.pack`, `ls1.pack`)

Build private shader packs offline on your PC from your own legally owned Steam Lossless Scaling DLL (requires Node.js + `glslangValidator` + `spirv-val` for `pack_lsfg4.py` and `pack_ls1.py`). Both scripts also run `spirv-opt` by default. Pass `--no-opt` to skip optimization.

```bash
# A) LSFG 3.1 Performance -> out/lsfg/lsfg.pack (from LS 3.1/3.2 DLL with native SPIR-V)
python3 -B lsfg/pack_lsfg.py --dll <path-to-your-Lossless-3.1.dll> --ls-version 3.1 --out out/lsfg/lsfg.pack
python3 -B lsfg/pack_lsfg.py --inspect out/lsfg/lsfg.pack

# B) LSFG 4.0 (33 shaders: 401..432 + 10-bit HDR variant, 4K 25%/33%/50% graphs) -> out/lsfg/lsfg4.pack (from Steam LS 3.3.0.0 DLL)
python3 -B lsfg/pack_lsfg4.py --dll <path-to-your-Lossless-3.3.dll> --out out/lsfg/lsfg4.pack
python3 -B lsfg/pack_lsfg4.py --inspect out/lsfg/lsfg4.pack

# C) LS1 Performance Spatial Finish (sharpness 0..4, works with BOTH LS 3.1/3.2 and Steam 3.3.0.0 DLL) -> out/lsfg/ls1.pack
python3 -B lsfg/pack_ls1.py --dll <path-to-your-local-dll> --out out/lsfg/ls1.pack
python3 -B lsfg/pack_ls1.py --inspect out/lsfg/ls1.pack

# Run all self-contained unit tests (no proprietary DLL needed)
python3 -m unittest discover -s lsfg -p "test_*.py" -v
```

---

## 5. Copy to PS5 (`/data/helixsr/` & `/data/ps5-lsfg/`)

Copy generated `.hxbin` and `.f4bin` files to `/data/helixsr/` and your `.pack` files (`lsfg.pack`, `lsfg4.pack`, `ls1.pack`) to `/data/ps5-lsfg/` on your PS5 (see **[BYOF-GUIDE.md](https://github.com/mateusgiordani/ps5-helixfx/blob/main/docs/BYOF-GUIDE.md)** in `ps5-helixfx` for the full filename table and shader-cache notes).

## Related Links

- **[ps5-helixfx](https://github.com/mateusgiordani/ps5-helixfx)** — PS5 BYOF payload runtime (Model E, Model K, FSR4, and built-in sandbox `nullfs` self-mount)
- **[helixsr-ps5-showcase](https://github.com/mateusgiordani/helixsr-ps5-showcase)** — PS5 visual comparisons, zoomed crops, and benchmark results
- **[windystrife/ps5-vicefx](https://github.com/windystrife/ps5-vicefx)** — upstream ViceFX project

## License

The combined work is **GPL-3.0-only**. See [LICENSE](LICENSE). Individual files retain their copyright and SPDX notices, including GPL-3.0-or-later where indicated.
