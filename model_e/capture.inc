// SPDX-License-Identifier: GPL-3.0-only
// Local NGX test only. Capture Vulkan resource descriptions and uploads from our synthetic frame.
#include <map>
#include <fstream>
#include <string>
#include <cstdlib>
static std::ofstream trace, payload;
static std::map<uintptr_t, unsigned> handles;
template <class T> unsigned id(T h) {
    if (!h)
        return 0;
    return handles.emplace((uintptr_t)h, unsigned(handles.size() + 1)).first->second;
}
template <class... T> void emit(const char *name, T... values) {
    trace << name;
    ((trace << " " << values), ...);
    trace << std::endl;
}
static uint64_t save(const void *data, size_t size) {
    auto pos = payload.tellp();
    payload.write((const char *)data, size);
    payload.flush();
    if (!payload)
        std::abort();
    return uint64_t(pos);
}
struct Mapping {
    void *data;
    uint64_t offset, size;
};
static std::map<VkDeviceMemory, Mapping> mapped;
static std::map<VkDeviceMemory, uint64_t> allocated;
static void snapshot(VkDeviceMemory mem) {
    auto m = mapped.at(mem);
    emit("upload", id(mem), m.offset, m.size, save(m.data, m.size));
}
#define CREATE(T)                                                                                              \
    static VkResult VKAPI_CALL recordCreate##T(VkDevice d, const Vk##T##CreateInfo *i,                         \
                                               const VkAllocationCallbacks *a, Vk##T *o)
#define BEGIN_CREATE(T)                                                                                        \
    auto rc = vkCreate##T(d, i, a, o);                                                                         \
    if (rc)                                                                                                    \
        return rc;                                                                                             \
    auto key = id(*o)
CREATE(Buffer) {
    BEGIN_CREATE(Buffer);
    emit("buffer", key, i->size, i->usage);
    return rc;
}
CREATE(Image) {
    BEGIN_CREATE(Image);
    emit("image", key, i->extent.width, i->extent.height, i->format, i->usage, i->mipLevels, i->arrayLayers);
    return rc;
}
CREATE(ImageView) {
    BEGIN_CREATE(ImageView);
    if (i->components.r || i->components.g || i->components.b || i->components.a)
        std::abort();
    emit("view", key, id(i->image), i->format);
    return rc;
}
CREATE(Sampler) {
    BEGIN_CREATE(Sampler);
    emit("sampler", key, i->magFilter, i->minFilter, i->mipmapMode, i->addressModeU, i->addressModeV,
         i->addressModeW, i->minLod, i->maxLod, i->borderColor, i->unnormalizedCoordinates);
    return rc;
}
CREATE(ShaderModule) {
    BEGIN_CREATE(ShaderModule);
    emit("shader", key, i->codeSize, save(i->pCode, i->codeSize));
    return rc;
}
CREATE(DescriptorSetLayout) {
    BEGIN_CREATE(DescriptorSetLayout);
    for (unsigned j = 0; j < i->bindingCount; j++) {
        auto b = i->pBindings[j];
        emit("layout", key, b.binding, b.descriptorType, b.descriptorCount,
             b.pImmutableSamplers ? id(b.pImmutableSamplers[0]) : 0);
    }
    return rc;
}
CREATE(PipelineLayout) {
    BEGIN_CREATE(PipelineLayout);
    if (i->setLayoutCount != 1 || i->pushConstantRangeCount)
        std::abort();
    emit("pl", key, id(i->pSetLayouts[0]));
    return rc;
}
static VkResult VKAPI_CALL recordCreateComputePipelines(VkDevice d, VkPipelineCache c, uint32_t n,
                                                        const VkComputePipelineCreateInfo *i,
                                                        const VkAllocationCallbacks *a, VkPipeline *o) {
    auto r = vkCreateComputePipelines(d, c, n, i, a, o);
    if (!r)
        for (unsigned j = 0; j < n; j++) {
            auto wave = (const VkPipelineShaderStageRequiredSubgroupSizeCreateInfo *)i[j].stage.pNext;
            if (!wave ||
                wave->sType != VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_REQUIRED_SUBGROUP_SIZE_CREATE_INFO ||
                wave->pNext || i[j].stage.flags || i[j].flags || i[j].pNext)
                std::abort();
            if (i[j].stage.pSpecializationInfo || strcmp(i[j].stage.pName, "main"))
                std::abort();
            emit("pipe", id(o[j]), id(i[j].layout), id(i[j].stage.module), wave->requiredSubgroupSize);
        }
    return r;
}
static VkResult VKAPI_CALL recordAllocateMemory(VkDevice d, const VkMemoryAllocateInfo *i,
                                                const VkAllocationCallbacks *a, VkDeviceMemory *o) {
    auto r = vkAllocateMemory(d, i, a, o);
    if (!r)
        allocated[*o] = i->allocationSize;
    return r;
}
static VkResult VKAPI_CALL recordBindBufferMemory(VkDevice d, VkBuffer b, VkDeviceMemory m, VkDeviceSize off) {
    emit("memory", id(b), id(m), off);
    return vkBindBufferMemory(d, b, m, off);
}
static VkResult VKAPI_CALL recordMapMemory(VkDevice d, VkDeviceMemory m, VkDeviceSize off, VkDeviceSize size,
                                           VkMemoryMapFlags f, void **p) {
    auto r = vkMapMemory(d, m, off, size, f, p);
    if (!r)
        mapped[m] = {*p, off, size == VK_WHOLE_SIZE ? allocated.at(m) - off : size};
    return r;
}
static void VKAPI_CALL recordUnmapMemory(VkDevice d, VkDeviceMemory m) {
    snapshot(m);
    mapped.erase(m);
    vkUnmapMemory(d, m);
}
static void VKAPI_CALL recordUpdateDescriptorSets(VkDevice d, uint32_t n, const VkWriteDescriptorSet *w,
                                                  uint32_t c, const VkCopyDescriptorSet *cp) {
    if (c)
        std::abort();
    for (unsigned j = 0; j < n; j++)
        for (unsigned k = 0; k < w[j].descriptorCount; k++) {
            auto &x = w[j];
            if (x.descriptorType == VK_DESCRIPTOR_TYPE_STORAGE_BUFFER ||
                x.descriptorType == VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER) {
                auto b = x.pBufferInfo[k];
                emit("buf", id(x.dstSet), x.dstBinding, x.dstArrayElement + k, x.descriptorType, id(b.buffer),
                     b.offset, b.range);
            } else {
                auto b = x.pImageInfo[k];
                emit("img", id(x.dstSet), x.dstBinding, x.dstArrayElement + k, x.descriptorType,
                     x.descriptorType == VK_DESCRIPTOR_TYPE_SAMPLER ? id(b.sampler) : id(b.imageView));
            }
        }
    vkUpdateDescriptorSets(d, n, w, c, cp);
}
static unsigned currentPipe, currentSet;
static void VKAPI_CALL recordCmdBindPipeline(VkCommandBuffer c, VkPipelineBindPoint p, VkPipeline v) {
    currentPipe = id(v);
    vkCmdBindPipeline(c, p, v);
}
static void VKAPI_CALL recordCmdBindDescriptorSets(VkCommandBuffer c, VkPipelineBindPoint p, VkPipelineLayout l,
                                                   uint32_t start, uint32_t n, const VkDescriptorSet *s,
                                                   uint32_t count, const uint32_t *o) {
    if (n != 1 || start || count)
        std::abort();
    currentSet = id(s[0]);
    vkCmdBindDescriptorSets(c, p, l, start, n, s, count, o);
}
static void VKAPI_CALL recordCmdDispatch(VkCommandBuffer c, uint32_t x, uint32_t y, uint32_t z) {
    emit("dispatch", currentPipe, currentSet, x, y, z);
    ++dispatches;
    vkCmdDispatch(c, x, y, z);
}
static void VKAPI_CALL recordCmdCopyBuffer(VkCommandBuffer c, VkBuffer a, VkBuffer b, uint32_t n,
                                           const VkBufferCopy *r) {
    for (unsigned i = 0; i < n; i++)
        emit("copy", id(a), id(b), r[i].srcOffset, r[i].dstOffset, r[i].size);
    vkCmdCopyBuffer(c, a, b, n, r);
}
static void VKAPI_CALL recordCmdFillBuffer(VkCommandBuffer c, VkBuffer b, VkDeviceSize off, VkDeviceSize sz,
                                           uint32_t v) {
    emit("fill", id(b), off, sz, v);
    vkCmdFillBuffer(c, b, off, sz, v);
}
static void VKAPI_CALL recordCmdClearColorImage(VkCommandBuffer c, VkImage a, VkImageLayout l,
                                                const VkClearColorValue *v, uint32_t n,
                                                const VkImageSubresourceRange *r) {
    emit("clear", id(a), v->uint32[0], v->uint32[1], v->uint32[2], v->uint32[3]);
    vkCmdClearColorImage(c, a, l, v, n, r);
}
static void VKAPI_CALL recordCmdCopyBufferToImage(VkCommandBuffer c, VkBuffer b, VkImage i, VkImageLayout l,
                                                  uint32_t n, const VkBufferImageCopy *r) {
    std::abort();
}
static void VKAPI_CALL recordCmdCopyImageToBuffer(VkCommandBuffer c, VkImage i, VkImageLayout l, VkBuffer b,
                                                  uint32_t n, const VkBufferImageCopy *r) {
    std::abort();
}
static PFN_vkVoidFunction VKAPI_CALL gdpa(VkDevice d, const char *n) {
    ++requests;
#define RECORD(f)                                                                                              \
    if (!strcmp(n, "vk" #f))                                                                                   \
    return (PFN_vkVoidFunction)record##f
    RECORD(CmdCopyBufferToImage);
    RECORD(CmdCopyImageToBuffer);
    RECORD(CreateBuffer);
    RECORD(CreateImage);
    RECORD(CreateImageView);
    RECORD(CreateSampler);
    RECORD(CreateShaderModule);
    RECORD(CreateDescriptorSetLayout);
    RECORD(CreatePipelineLayout);
    RECORD(CreateComputePipelines);
    RECORD(AllocateMemory);
    RECORD(BindBufferMemory);
    RECORD(MapMemory);
    RECORD(UnmapMemory);
    RECORD(UpdateDescriptorSets);
    RECORD(CmdBindPipeline);
    RECORD(CmdBindDescriptorSets);
    RECORD(CmdDispatch);
    RECORD(CmdCopyBuffer);
    RECORD(CmdFillBuffer);
    RECORD(CmdClearColorImage);
    return vkGetDeviceProcAddr(d, n);
}
