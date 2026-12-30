// SPDX-License-Identifier: GPL-3.0-only
// External binary bundle format (HXPS5B01) for Bring-Your-Own-File (BYOF) HelixSR Model E on PS5.
// Carries zero embedded model data; validated completely before any Vulkan resource is created.
#pragma once
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static constexpr char HX_BUNDLE_MAGIC[8] = {'H', 'X', 'P', 'S', '5', 'B', '0', '1'};
static constexpr uint32_t HX_BUNDLE_VERSION = 1u;
static constexpr uint32_t HX_BUNDLE_FLAG_WAVE32 = 1u << 2;
static constexpr uint32_t HX_WAVE32_TAG = 0x4832u;
static constexpr uint32_t HX_BUNDLE_FLAG_WAVE64 = 1u << 0;
static constexpr uint32_t HX_BUNDLE_FLAG_MVLO = 1u << 1;

static constexpr uint32_t HX_MAX_PIPES = 24u;
static constexpr uint32_t HX_MAX_BUFFERS = 128u;
static constexpr uint32_t HX_MAX_IMAGES = 64u;
static constexpr uint32_t HX_MAX_LAYOUTS = 512u;
static constexpr uint32_t HX_MAX_DESCRIPTORS = 4096u;
static constexpr uint32_t HX_MAX_DISPATCHES = 128u;
static constexpr uint32_t HX_MAX_PLANS = 3u;
static constexpr uint32_t HX_MAX_PASSES_PER_FRAME = 32u;
static constexpr uint32_t HX_MAX_RES_ID = 512u;
static constexpr uint32_t HX_UBO_BYTES = 8192u;
/* vram_bytes is the resources' sizes plus this much to spare. The session's reservation adds its own 16 MiB once, for
 * every family, so the spare is taken off there: counted twice, it was 16 MiB nothing ever used. */
static constexpr uint64_t HX_EST_SPARE = 16ull << 20;
static inline uint64_t hx_bundle_need(uint64_t vram_bytes)
{
    return vram_bytes > HX_EST_SPARE ? vram_bytes - HX_EST_SPARE : vram_bytes;
}
static constexpr uint32_t HX_MAX_FILE_BYTES = 64u * 1024u * 1024u;
static constexpr uint32_t HX_NO_DATA = 0xffffffffu;
static constexpr uint32_t HX_SPV_MAGIC = 0x07230203u;

struct HxBundleHeader
{
    char magic[8];
    uint32_t version;
    uint32_t flags;
    uint32_t lw, lh, ow, oh;
    uint32_t vram_bytes;
    uint32_t ubo_bytes;
    uint32_t n_buffers;
    uint32_t n_images;
    uint32_t n_layouts;
    uint32_t n_pipes;
    uint32_t n_descriptors;
    uint32_t n_dispatches;
    uint32_t n_plans;
    uint32_t blob_bytes;
    uint64_t payload_fnv64;
    uint64_t reserved;
};
static_assert(sizeof(HxBundleHeader) == 88, "HxBundleHeader layout");

struct HxBinBuffer
{
    uint32_t id;
    uint32_t size;
    uint32_t usage;
    uint32_t data_off; /* HX_NO_DATA = zero-initialized */
};
static_assert(sizeof(HxBinBuffer) == 16, "HxBinBuffer layout");

struct HxBinImage
{
    uint32_t id;
    uint32_t w;
    uint32_t h;
    uint32_t fmt;
};
static_assert(sizeof(HxBinImage) == 16, "HxBinImage layout");

struct HxBinLayout
{
    uint32_t slot;
    uint32_t type;
    uint32_t count;
};
static_assert(sizeof(HxBinLayout) == 12, "HxBinLayout layout");

struct HxBinPipe
{
    uint32_t spv_off;
    uint32_t spv_words;
    uint32_t layout_first;
    uint32_t layout_count;
};
static_assert(sizeof(HxBinPipe) == 16, "HxBinPipe layout");

struct HxBinDescriptor
{
    uint32_t slot;
    uint32_t element;
    uint32_t type;
    uint32_t resource;
    uint32_t offset;
    uint32_t pad;
    uint64_t bytes;
};
static_assert(sizeof(HxBinDescriptor) == 32, "HxBinDescriptor layout");

struct HxBinDispatch
{
    uint32_t pipeline;
    uint32_t x, y, z;
    uint32_t desc_first;
    uint32_t desc_count;
};
static_assert(sizeof(HxBinDispatch) == 24, "HxBinDispatch layout");

struct HxBinPlan
{
    uint32_t start;
    uint32_t count;
    uint32_t args_off;
    uint32_t x, y, prevY, prevX, y2, x2, reset;
};
static_assert(sizeof(HxBinPlan) == 40, "HxBinPlan layout");

struct HxBundleView
{
    HxBundleHeader hdr;
    const HxBinBuffer *buffers;
    const HxBinImage *images;
    const HxBinLayout *layouts;
    const HxBinPipe *pipes;
    const uint8_t *descriptors;
    // Odd layout counts leave this wire table only four-byte aligned.
    HxBinDescriptor descriptor(uint32_t index) const
    {
        HxBinDescriptor d;
        memcpy(&d, descriptors + index * sizeof(d), sizeof(d));
        return d;
    }
    const HxBinDispatch *dispatches;
    const HxBinPlan *plans;
    const uint8_t *blob;
};

static inline uint64_t hx_bundle_fnv64(const uint8_t *data, size_t bytes, uint64_t h = 14695981039346656037ull)
{
    for (size_t i = 0; i < bytes; i++)
        h = (h ^ (uint64_t)data[i]) * 1099511628211ull;
    return h;
}

static inline void hx_bundle_path(char *dst, size_t cap, const char *dir, uint32_t lw, uint32_t lh, uint32_t ow,
                                  uint32_t oh)
{
    snprintf(dst, cap, "%s/model-e-%ux%u-%ux%u.hxbin", dir, lw, lh, ow, oh);
}

static inline bool hx_bundle_err(char *err, size_t cap, const char *msg)
{
    if (err && cap)
        snprintf(err, cap, "%s", msg);
    return false;
}

static inline bool hx_bundle_check_header(const HxBundleHeader &h, size_t *expected_total, char *err = nullptr,
                                          size_t err_cap = 0)
{
    if (memcmp(h.magic, HX_BUNDLE_MAGIC, sizeof(HX_BUNDLE_MAGIC)) != 0)
        return hx_bundle_err(err, err_cap, "bad bundle magic");
    if (h.version != HX_BUNDLE_VERSION)
        return hx_bundle_err(err, err_cap, "unsupported bundle version");
    if (h.reserved || (h.flags != (HX_BUNDLE_FLAG_WAVE64 | HX_BUNDLE_FLAG_MVLO) &&
                       h.flags != (HX_BUNDLE_FLAG_WAVE32 | HX_BUNDLE_FLAG_MVLO)))
        return hx_bundle_err(err, err_cap, "expected wave64 or wave32 with mvlo and no extensions");
    if (h.lw == 0 || h.lh == 0 || h.ow == 0 || h.oh == 0 || h.lw > h.ow || h.lh > h.oh || h.ow > 8192 || h.oh > 8192)
        return hx_bundle_err(err, err_cap, "invalid dimensions");
    if (h.ubo_bytes != HX_UBO_BYTES)
        return hx_bundle_err(err, err_cap, "unexpected UBO size");
    if (h.n_buffers == 0 || h.n_buffers > HX_MAX_BUFFERS)
        return hx_bundle_err(err, err_cap, "buffer count out of range");
    if (h.n_images == 0 || h.n_images > HX_MAX_IMAGES)
        return hx_bundle_err(err, err_cap, "image count out of range");
    if (h.n_layouts == 0 || h.n_layouts > HX_MAX_LAYOUTS)
        return hx_bundle_err(err, err_cap, "layout count out of range");
    if (h.n_pipes == 0 || h.n_pipes > HX_MAX_PIPES)
        return hx_bundle_err(err, err_cap, "pipeline count out of range");
    if (h.n_descriptors == 0 || h.n_descriptors > HX_MAX_DESCRIPTORS)
        return hx_bundle_err(err, err_cap, "descriptor count out of range");
    if (h.n_dispatches == 0 || h.n_dispatches > HX_MAX_DISPATCHES)
        return hx_bundle_err(err, err_cap, "dispatch count out of range");
    if (h.n_plans != HX_MAX_PLANS)
        return hx_bundle_err(err, err_cap, "expected 3 frame plans (initial, odd, even)");
    if (h.blob_bytes < 16u || (h.blob_bytes & 3u) != 0)
        return hx_bundle_err(err, err_cap, "invalid blob size");
    const uint64_t total = (uint64_t)sizeof(HxBundleHeader) +
                           (uint64_t)h.n_buffers * sizeof(HxBinBuffer) +
                           (uint64_t)h.n_images * sizeof(HxBinImage) +
                           (uint64_t)h.n_layouts * sizeof(HxBinLayout) +
                           (uint64_t)h.n_pipes * sizeof(HxBinPipe) +
                           (uint64_t)h.n_descriptors * sizeof(HxBinDescriptor) +
                           (uint64_t)h.n_dispatches * sizeof(HxBinDispatch) +
                           (uint64_t)h.n_plans * sizeof(HxBinPlan) +
                           (uint64_t)h.blob_bytes;
    if (total > HX_MAX_FILE_BYTES)
        return hx_bundle_err(err, err_cap, "bundle exceeds size limit");
    if (expected_total)
        *expected_total = (size_t)total;
    return true;
}

/* The header and every table, i.e. all of the file but its blob. */
static constexpr size_t HX_MAX_TABLE_BYTES =
    sizeof(HxBundleHeader) + HX_MAX_BUFFERS * sizeof(HxBinBuffer) + HX_MAX_IMAGES * sizeof(HxBinImage) +
    HX_MAX_LAYOUTS * sizeof(HxBinLayout) + HX_MAX_PIPES * sizeof(HxBinPipe) +
    HX_MAX_DESCRIPTORS * sizeof(HxBinDescriptor) + HX_MAX_DISPATCHES * sizeof(HxBinDispatch) +
    HX_MAX_PLANS * sizeof(HxBinPlan);

/* raw: the first (total - blob_bytes) bytes of a file whose checksum the caller has verified. With blob_there the
 * whole file is in memory and the shaders' first words are checked too; without it the caller checks each shader as
 * it reads it, and out->blob is null. */
static inline bool hx_bundle_parse_tables(const uint8_t *raw, HxBundleView *out, bool blob_there, char *err = nullptr,
                                          size_t err_cap = 0)
{
    HxBundleHeader h{};
    memcpy(&h, raw, sizeof(h));
    if (!hx_bundle_check_header(h, nullptr, err, err_cap))
        return false;

    size_t off = sizeof(HxBundleHeader);
    auto take = [&](size_t n, size_t elem) -> const uint8_t * {
        const uint8_t *p = raw + off;
        off += n * elem;
        return p;
    };
    out->hdr = h;
    out->buffers = reinterpret_cast<const HxBinBuffer *>(take(h.n_buffers, sizeof(HxBinBuffer)));
    out->images = reinterpret_cast<const HxBinImage *>(take(h.n_images, sizeof(HxBinImage)));
    out->layouts = reinterpret_cast<const HxBinLayout *>(take(h.n_layouts, sizeof(HxBinLayout)));
    out->pipes = reinterpret_cast<const HxBinPipe *>(take(h.n_pipes, sizeof(HxBinPipe)));
    out->descriptors = take(h.n_descriptors, sizeof(HxBinDescriptor));
    out->dispatches = reinterpret_cast<const HxBinDispatch *>(take(h.n_dispatches, sizeof(HxBinDispatch)));
    out->plans = reinterpret_cast<const HxBinPlan *>(take(h.n_plans, sizeof(HxBinPlan)));
    out->blob = blob_there ? raw + off : nullptr;

    uint64_t estimate = 8ull * HX_UBO_BYTES + HX_EST_SPARE;
    const HxBinBuffer *buffers[HX_MAX_RES_ID]{};
    bool has_img[HX_MAX_RES_ID]{};
    for (uint32_t i = 0; i < h.n_buffers; i++)
    {
        const HxBinBuffer &b = out->buffers[i];
        if (b.id < 2u || b.id >= HX_MAX_RES_ID || buffers[b.id] || b.size == 0)
            return hx_bundle_err(err, err_cap, "invalid buffer entry");
        estimate += b.size;
        buffers[b.id] = &b;
        if (b.data_off != HX_NO_DATA)
        {
            if ((b.data_off & 3u) != 0 || (uint64_t)b.data_off + b.size > h.blob_bytes)
                return hx_bundle_err(err, err_cap, "buffer upload out of bounds");
        }
    }
    for (uint32_t i = 0; i < h.n_images; i++)
    {
        const HxBinImage &im = out->images[i];
        if (im.id == 0 || im.id >= HX_MAX_RES_ID || has_img[im.id] || im.w == 0 || im.h == 0 || im.w > 8192 || im.h > 8192)
            return hx_bundle_err(err, err_cap, "invalid image entry");
        if (im.fmt != 97 && im.fmt != 83 && im.fmt != 100 && im.fmt != 37 && im.fmt != 44)
            return hx_bundle_err(err, err_cap, "unsupported internal image format");
        estimate += uint64_t(im.w) * im.h * (im.fmt == 97 ? 8u : 4u);
        has_img[im.id] = true;
    }
    if (estimate != h.vram_bytes)
        return hx_bundle_err(err, err_cap, "inconsistent VRAM estimate");
    for (uint32_t i = 0; i < h.n_pipes; i++)
    {
        const HxBinPipe &p = out->pipes[i];
        if (p.spv_words < 5u || (p.spv_off & 3u) != 0 ||
            (uint64_t)p.spv_off + (uint64_t)p.spv_words * 4ull > h.blob_bytes)
            return hx_bundle_err(err, err_cap, "shader out of bounds");
        if (out->blob)
        {
            uint32_t magic = 0;
            memcpy(&magic, out->blob + p.spv_off, 4);
            if (magic != HX_SPV_MAGIC)
                return hx_bundle_err(err, err_cap, "invalid SPIR-V magic");
            uint32_t generator = 0;
            memcpy(&generator, out->blob + p.spv_off + 8, 4);
            if ((generator == HX_WAVE32_TAG) != ((h.flags & HX_BUNDLE_FLAG_WAVE32) != 0))
                return hx_bundle_err(err, err_cap, "SPIR-V wave profile mismatch");
        }
        if (p.layout_count == 0 || p.layout_count > 32u ||
            (uint64_t)p.layout_first + p.layout_count > h.n_layouts)
            return hx_bundle_err(err, err_cap, "pipeline layout out of bounds");
        const auto *layout = out->layouts + p.layout_first;
        for (uint32_t j = 0; j < p.layout_count; ++j)
        {
            const auto &l = layout[j];
            if (l.slot >= 128 || !l.count || l.count > 32 ||
                (l.type != 0 && l.type != 2 && l.type != 3 && l.type != 6 && l.type != 7))
                return hx_bundle_err(err, err_cap, "invalid descriptor layout");
            for (uint32_t k = 0; k < j; ++k)
                if (layout[k].slot == l.slot)
                    return hx_bundle_err(err, err_cap, "duplicate layout slot");
        }
    }
    for (uint32_t i = 0; i < h.n_dispatches; i++)
    {
        const HxBinDispatch &d = out->dispatches[i];
        if (d.pipeline >= h.n_pipes || d.x == 0 || d.y == 0 || d.z == 0 ||
            (uint64_t)d.desc_first + d.desc_count > h.n_descriptors)
            return hx_bundle_err(err, err_cap, "dispatch out of bounds");
        const auto &pipe = out->pipes[d.pipeline];
        const auto *layout = out->layouts + pipe.layout_first;
        uint32_t seen[32]{}, required = 0;
        for (uint32_t k = 0; k < pipe.layout_count; ++k)
            required += layout[k].count;
        if (required != d.desc_count)
            return hx_bundle_err(err, err_cap, "incomplete descriptor coverage");
        for (uint32_t j = 0; j < d.desc_count; j++)
        {
            const auto r = out->descriptor(d.desc_first + j);
            uint32_t k = 0;
            while (k < pipe.layout_count && layout[k].slot != r.slot) ++k;
            if (k == pipe.layout_count || layout[k].type != r.type || r.element >= layout[k].count ||
                (seen[k] & (1u << r.element)))
                return hx_bundle_err(err, err_cap, "invalid or duplicate descriptor");
            seen[k] |= 1u << r.element;
            if (r.type == 6u || r.type == 7u)
            {
                const bool ring = r.resource == 1u;
                const auto *buf = r.resource < HX_MAX_RES_ID ? buffers[r.resource] : nullptr;
                if (ring ? r.type != 6u : !buf || !(buf->usage & (r.type == 6u ? 0x10u : 0x20u)))
                    return hx_bundle_err(err, err_cap, "invalid buffer resource or usage");
                const uint32_t size = ring ? h.ubo_bytes : buf->size;
                // VK_WHOLE_SIZE is used by storage buffers in existing captures.
                if (r.offset >= size || !r.bytes ||
                    (r.bytes > size - r.offset && !(r.type == 7u && r.bytes == UINT64_MAX)))
                    return hx_bundle_err(err, err_cap, "buffer slice out of bounds");
            }
            else if (r.type == 0u)
            {
                if (r.resource > 1u)
                    return hx_bundle_err(err, err_cap, "invalid sampler id");
            }
            else if (r.type == 2u || r.type == 3u)
            {
                if (r.resource >= HX_MAX_RES_ID)
                {
                    if (r.resource >= HX_MAX_RES_ID + 4u)
                        return hx_bundle_err(err, err_cap, "external image id out of range");
                }
                else if (!has_img[r.resource])
                    return hx_bundle_err(err, err_cap, "missing image resource");
            }
            else
                return hx_bundle_err(err, err_cap, "unsupported descriptor type");
        }
    }
    for (uint32_t i = 0; i < h.n_plans; i++)
    {
        const HxBinPlan &p = out->plans[i];
        if (p.count == 0 || p.count > HX_MAX_PASSES_PER_FRAME ||
            (uint64_t)p.start + p.count > h.n_dispatches)
            return hx_bundle_err(err, err_cap, "plan dispatch range out of bounds");
        if ((p.args_off & 3u) != 0 || (uint64_t)p.args_off + h.ubo_bytes > h.blob_bytes)
            return hx_bundle_err(err, err_cap, "plan UBO template out of bounds");
        const uint32_t offs[7] = {p.x, p.y, p.prevY, p.prevX, p.y2, p.x2, p.reset};
        for (unsigned j = 0; j < 7; ++j)
        {
            const bool optional = i == 0 && (j == 2 || j == 3 || j == 6);
            const uint32_t o = offs[j];
            if ((!optional && !o) || (o & 3u) || o > h.ubo_bytes - 4u)
                return hx_bundle_err(err, err_cap, "plan patch offset out of bounds");
        }
        if (!!p.prevY != !!p.prevX)
            return hx_bundle_err(err, err_cap, "incomplete previous jitter pair");
    }
    return true;
}

// Vulkan descriptor types 0..7. Shared with f4_dpool_make.
static constexpr uint32_t HX_POOL_SETS = 257;
static constexpr uint32_t HX_POOL_COUNTS[] = {256, 8, 512, 257, 0, 0, 2048, 1024};
static inline bool hx_bundle_fits_pool(const HxBundleView &v, unsigned ring, bool filter)
{
    uint32_t sets = filter ? ring : 0, counts[8]{};
    counts[2] = counts[3] = counts[6] = sets;
    for (unsigned i = 0; i < 3; ++i)
    {
        const auto &plan = v.plans[i];
        const unsigned copies = i == 0 ? 1 : i == 1 ? ring / 2 : (ring + 1) / 2;
        sets += copies * plan.count;
        if (sets > HX_POOL_SETS) return false;
        for (unsigned j = 0; j < plan.count; ++j)
        {
            const auto &pipe = v.pipes[v.dispatches[plan.start + j].pipeline];
            for (unsigned k = 0; k < pipe.layout_count; ++k)
            {
                const auto &l = v.layouts[pipe.layout_first + k];
                counts[l.type] += l.count * copies;
                if (counts[l.type] > HX_POOL_COUNTS[l.type]) return false;
            }
        }
    }
    return true;
}

static inline bool hx_bundle_parse(const uint8_t *raw, size_t size, HxBundleView *out, char *err = nullptr,
                                   size_t err_cap = 0)
{
    if (!raw || !out || size < sizeof(HxBundleHeader))
        return hx_bundle_err(err, err_cap, "file smaller than header");
    HxBundleHeader h{};
    memcpy(&h, raw, sizeof(h));
    size_t expected = 0;
    if (!hx_bundle_check_header(h, &expected, err, err_cap))
        return false;
    if (size != expected)
        return hx_bundle_err(err, err_cap, "file length mismatch");
    if (hx_bundle_fnv64(raw + sizeof(HxBundleHeader), size - sizeof(HxBundleHeader)) != h.payload_fnv64)
        return hx_bundle_err(err, err_cap, "payload checksum mismatch");
    return hx_bundle_parse_tables(raw, out, true, err, err_cap);
}
