// SPDX-License-Identifier: GPL-3.0-only
// Build with MinGW and the public NGX headers. Run only from the ignored artifacts directory.
#define NOMINMAX
#include <windows.h>
#include "helixsr_history.h"
#include "hx_bundle.h"
#include <vulkan/vulkan.h>
#include <nvsdk_ngx_vk.h>
#include <cstdio>
#include <cstring>
#include <vector>
#include <filesystem>
#define VK(call)                                                                                               \
    do {                                                                                                       \
        auto rc = (call);                                                                                      \
        if (rc != VK_SUCCESS) {                                                                                \
            printf("line %d vk %d\n", __LINE__, int(rc));                                                      \
            return 1;                                                                                          \
        }                                                                                                      \
    } while (0)
#define NG(call)                                                                                               \
    do {                                                                                                       \
        auto r = (call);                                                                                       \
        printf("line %d NGX %x\n", __LINE__, unsigned(r));                                                     \
        if (r != 1)                                                                                            \
            return 2;                                                                                          \
    } while (0)
static int requests = 0, dispatches = 0;
#include "capture.inc"
#include "pattern.inc"
static PFN_vkVoidFunction VKAPI_CALL gipa(VkInstance d, const char *n) {
    if (!strcmp(n, "vkGetDeviceProcAddr"))
        return (PFN_vkVoidFunction)gdpa;
    return vkGetInstanceProcAddr(d, n);
}
int main(int argc, char **argv) {
    if (argc == 3 && !strcmp(argv[1], "--verify")) {
        std::ifstream input(argv[2], std::ios::binary | std::ios::ate);
        const auto length = input.tellg();
        if (length <= 0 || length > (64 << 20)) return 60;
        std::vector<uint8_t> raw(static_cast<size_t>(length));
        if (!input.seekg(0).read(reinterpret_cast<char *>(raw.data()), length)) return 61;
        HxBundleView view{};
        char reason[160]{};
        if (!hx_bundle_parse(raw.data(), raw.size(), &view, reason, sizeof(reason))) {
            fprintf(stderr, "Native validation failed: %s\n", reason);
            return 62;
        }
        return 0;
    }
    auto dir = std::filesystem::current_path();
    while (dir.has_relative_path() && dir.filename() != "artifacts")
        dir = dir.parent_path();
    if (dir.filename() != "artifacts")
        return 8;
    trace.open("frame.txt");
    payload.open("frame.bin", std::ios::binary);
    if (!trace || !payload)
        return 9;
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX);
    setbuf(stdout, nullptr);
    auto lib = LoadLibraryW(L".\\helixsr.dll");
    if (!lib)
        return 3;
#define LOAD(n)                                                                                                \
    auto n = (decltype(&NVSDK_NGX_VULKAN_##n))GetProcAddress(lib, "NVSDK_NGX_VULKAN_" #n);                     \
    if (!n)                                                                                                    \
    return 4
    LOAD(Init);
    LOAD(AllocateParameters);
    LOAD(CreateFeature);
    LOAD(EvaluateFeature);
    VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
    app.apiVersion = VK_API_VERSION_1_3;
    VkInstanceCreateInfo ci{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
    ci.pApplicationInfo = &app;
    VkInstance inst;
    VK(vkCreateInstance(&ci, nullptr, &inst));
    uint32_t n = 0;
    VK(vkEnumeratePhysicalDevices(inst, &n, nullptr));
    std::vector<VkPhysicalDevice> devices(n);
    VK(vkEnumeratePhysicalDevices(inst, &n, devices.data()));
    if (devices.empty())
        return 7;
    VkPhysicalDevice gpu = devices.front();
    for (auto d : devices) {
        VkPhysicalDeviceProperties p;
        vkGetPhysicalDeviceProperties(d, &p);
        if (p.deviceType == VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU)
            gpu = d;
    }
    VkPhysicalDeviceSubgroupSizeControlFeatures subgroup{
        VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_SUBGROUP_SIZE_CONTROL_FEATURES};
    VkPhysicalDeviceVulkan12Features f12{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES, &subgroup};
    VkPhysicalDeviceVulkan11Features f11{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_1_FEATURES, &f12};
    VkPhysicalDeviceFeatures2 features{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_FEATURES_2, &f11};
    vkGetPhysicalDeviceFeatures2(gpu, &features);
    if (!subgroup.subgroupSizeControl)
        return 6;
    uint32_t nq = 0;
    vkGetPhysicalDeviceQueueFamilyProperties(gpu, &nq, nullptr);
    std::vector<VkQueueFamilyProperties> families(nq);
    vkGetPhysicalDeviceQueueFamilyProperties(gpu, &nq, families.data());
    uint32_t family = 0;
    while (family < nq && !(families[family].queueFlags & VK_QUEUE_COMPUTE_BIT))
        ++family;
    if (family == nq)
        return 7;
    float priority = 1;
    VkDeviceQueueCreateInfo qci{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
    qci.queueFamilyIndex = family;
    qci.queueCount = 1;
    qci.pQueuePriorities = &priority;
    VkDeviceCreateInfo di{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, &features};
    di.queueCreateInfoCount = 1;
    di.pQueueCreateInfos = &qci;
    VkDevice dev;
    VK(vkCreateDevice(gpu, &di, nullptr, &dev));
    VkQueue queue;
    vkGetDeviceQueue(dev, family, 0, &queue);
    VkCommandPoolCreateInfo pci{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
    pci.queueFamilyIndex = family;
    pci.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
    VkCommandPool pool;
    VK(vkCreateCommandPool(dev, &pci, nullptr, &pool));
    VkCommandBufferAllocateInfo ca{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
    ca.commandPool = pool;
    ca.commandBufferCount = 1;
    VkCommandBuffer cmd;
    VK(vkAllocateCommandBuffers(dev, &ca, &cmd));
    VkCommandBufferBeginInfo begin{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
    VK(vkBeginCommandBuffer(cmd, &begin));
    NG(Init(1, L".", inst, gpu, dev, gipa, gdpa, nullptr, NVSDK_NGX_Version_API));
    printf("requests %d\n", requests);
    NVSDK_NGX_Parameter *p = nullptr;
    NG(AllocateParameters(&p));
    unsigned quality=2;
    unsigned w = 256, h = 144, W = 384, H = 216;
    bool gap=false, continuous=false, sequence=false, resetAll=false, mvlo=false;
    float jitterX=0, jitterY=0, scaleX=1, scaleY=1, preExposure=1;
    for(int i=1;i<argc;i++){
        if(!strcmp(argv[i],"--sequence")) sequence=true;
        else if(!strcmp(argv[i],"--gap")) sequence=gap=true;
        else if(!strcmp(argv[i],"--continuous")) sequence=continuous=true;
        else if(!strcmp(argv[i],"--reset-all")) sequence=resetAll=true;
        else if(!strcmp(argv[i],"--mvlo")) mvlo=true;
        else if(!strcmp(argv[i],"--4k1440")) {w=2560; h=1440; W=3840; H=2160; quality=2;}
        else if(!strcmp(argv[i],"--native1440")) {w=W=2560; h=H=1440; quality=NVSDK_NGX_PerfQuality_Value_DLAA;}
        else if(!strcmp(argv[i],"--4k1080")) {w=1920; h=1080; W=3840; H=2160; quality=0;}
        else if(!strcmp(argv[i],"--4k720")) {w=1280; h=720; W=3840; H=2160; quality=3;}
        else if(!strcmp(argv[i],"--quality1440")) {w=1706; h=960; W=2560; H=1440; quality=2;}
        else if(!strcmp(argv[i],"--e33")) {w=1280; h=720; W=2560; H=1440; quality=0;}
        else if(!strcmp(argv[i],"--1440p")) {w=1920; h=1080; W=2560; H=1440;}
        else if(!strcmp(argv[i],"--jitter") && i+2<argc){jitterX=std::stof(argv[++i]); jitterY=std::stof(argv[++i]);}
        else if(!strcmp(argv[i],"--pre-exposure") && i+1<argc) preExposure=std::stof(argv[++i]);
        else if(!strcmp(argv[i],"--mv-scale") && i+2<argc){scaleX=std::stof(argv[++i]); scaleY=std::stof(argv[++i]);}
        else if(!strcmp(argv[i],"--1080p")){
        w = 1280;
        h = 720;
        W = 1920;
        H = 1080;
        } else return 1;
    }
    p->Set("Width", w);
    p->Set("Height", h);
    p->Set("OutWidth", W);
    p->Set("OutHeight", H);
    p->Set("PerfQualityValue", int(quality));
    p->Set("DLSS.Feature.Create.Flags", 1 | 8 | 64 | (mvlo ? NVSDK_NGX_DLSS_Feature_Flags_MVLowRes : 0));
    unsigned read = 0;
    p->Get("Width", &read);
    printf("param %u\n", read);
    NVSDK_NGX_Handle *handle = nullptr;
    NG(CreateFeature(cmd, NVSDK_NGX_Feature_SuperSampling, p, &handle));
    printf("requests %d\n", requests);
    VkPhysicalDeviceMemoryProperties mem;
    vkGetPhysicalDeviceMemoryProperties(gpu, &mem);
    TestBuffer input, output;
    if (!input.init(dev, mem, w * h * 8) || !output.init(dev, mem, W * H * 8))
        return 5;
    input.pattern(w, h);
    NVSDK_NGX_Resource_VK res[4]{};
    const char *names[] = {"Color", "Depth", "MotionVectors", "Output"};
    VkFormat formats[] = {VK_FORMAT_R16G16B16A16_SFLOAT, VK_FORMAT_R32_SFLOAT, VK_FORMAT_R16G16_SFLOAT,
                          VK_FORMAT_R16G16B16A16_SFLOAT};
    VkImageSubresourceRange range{VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
    for (int i = 0; i < 4; i++) {
        auto &r = res[i].Resource.ImageViewInfo;
        r.Width = (i < 2 || (mvlo && i==2)) ? w : W;
        r.Height = (i < 2 || (mvlo && i==2)) ? h : H;
        r.Format = formats[i];
        r.SubresourceRange = range;
        VkImageCreateInfo ic{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        ic.imageType = VK_IMAGE_TYPE_2D;
        ic.format = r.Format;
        ic.extent = {r.Width, r.Height, 1};
        ic.mipLevels = ic.arrayLayers = 1;
        ic.samples = VK_SAMPLE_COUNT_1_BIT;
        ic.usage = VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT |
                   VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_STORAGE_BIT;
        VK(vkCreateImage(dev, &ic, nullptr, &r.Image));
        VkMemoryRequirements req;
        vkGetImageMemoryRequirements(dev, r.Image, &req);
        VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};
        ai.allocationSize = req.size;
        while (!(req.memoryTypeBits & (1u << ai.memoryTypeIndex)))
            ai.memoryTypeIndex++;
        VkDeviceMemory memory;
        VK(vkAllocateMemory(dev, &ai, nullptr, &memory));
        VK(vkBindImageMemory(dev, r.Image, memory, 0));
        VkImageViewCreateInfo vi{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        vi.image = r.Image;
        vi.viewType = VK_IMAGE_VIEW_TYPE_2D;
        vi.format = r.Format;
        vi.subresourceRange = range;
        VK(vkCreateImageView(dev, &vi, nullptr, &r.ImageView));
        VkImageMemoryBarrier b{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
        b.newLayout = VK_IMAGE_LAYOUT_GENERAL;
        b.image = r.Image;
        b.subresourceRange = range;
        b.srcQueueFamilyIndex = b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        b.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
        vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0,
                             nullptr, 0, nullptr, 1, &b);
        VkClearColorValue color{};
        if (i == 0)
            color = {{0.3f, 0.5f, 0.9f, 1.f}};
        if (i == 1)
            color.float32[0] = (gap||continuous) ? 0.25f : 0.5f;
        if(i==2 && (gap||continuous)){
            color.float32[0]=2.f;
            color.float32[1]=-1.f;
        }
        if (!i) {
            auto reg = region(w, h);
            vkCmdCopyBufferToImage(cmd, input.buffer, r.Image, VK_IMAGE_LAYOUT_GENERAL, 1, &reg);
        } else
            vkCmdClearColorImage(cmd, r.Image, VK_IMAGE_LAYOUT_GENERAL, &color, 1, &range);
        emit("external", i, id(r.Image), id(r.ImageView), r.Width, r.Height, r.Format);
        // MinGW and the MSVC DLL order the overloaded NGX Set methods differently.
        // The first virtual slot takes a pointer in the DLL and a uint64 in MinGW.
        res[i].ReadWrite = i == 3;
        p->Set(names[i], (unsigned long long)&res[i]);
    }
    VkMemoryBarrier fence{VK_STRUCTURE_TYPE_MEMORY_BARRIER};
    fence.srcAccessMask = VK_ACCESS_MEMORY_WRITE_BIT;
    fence.dstAccessMask = VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT;
    vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, 0, 1,
                         &fence, 0, nullptr, 0, nullptr);
    p->Set("DLSS.Render.Subrect.Dimensions.Width", w);
    p->Set("DLSS.Render.Subrect.Dimensions.Height", h);
    // MSVC reverses the eight NGX overloads relative to the MinGW header.
    // Passing a float through the pointer slot silently leaves DLL defaults.
    auto setFloat=reinterpret_cast<PFN_NVSDK_NGX_Parameter_SetF>(
        GetProcAddress(lib,"NVSDK_NGX_Parameter_SetF"));
    if(!setFloat){
#if defined(__MINGW64__)
        auto slots=*reinterpret_cast<void***>(p);
        setFloat=reinterpret_cast<PFN_NVSDK_NGX_Parameter_SetF>(slots[6]);
#else
        return 11;
#endif
    }
    setFloat(p,"Jitter.Offset.X",jitterX);
    setFloat(p,"Jitter.Offset.Y",jitterY);
    setFloat(p,"MV.Scale.X",scaleX);
    setFloat(p,"MV.Scale.Y",scaleY);
    setFloat(p,"DLSS.Pre.Exposure",preExposure);
    std::ofstream result("reference.rgba16",std::ios::binary);
    std::map<VkDeviceMemory,std::vector<unsigned char>> previous;
    HxHistory history;
    const unsigned phases[]={0,1,2,0,0};
    for(unsigned frame=0;frame<(sequence?5u:1u);++frame){
    if(frame){
        VK(vkResetCommandBuffer(cmd,0));
        VK(vkBeginCommandBuffer(cmd,&begin));
        vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,0,1,&fence,0,nullptr,0,nullptr);
        input.pattern(w,h,phases[frame]);
        auto src=region(w,h);
        vkCmdCopyBufferToImage(cmd,input.buffer,res[0].Resource.ImageViewInfo.Image,VK_IMAGE_LAYOUT_GENERAL,1,&src);
        vkCmdPipelineBarrier(cmd,VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,0,1,&fence,0,nullptr,0,nullptr);
        emit("next",frame,phases[frame]);
    }
    HxHistory::Step step{};
    if(gap||continuous){
        const float jx[]={0,.25f,-.375f,0,0}, jy[]={0,-.125f,.3125f,0,0};
        step=history.plan(frame+1+(gap && frame>=3),jx[frame],jy[frame],frame==4);
        if(step.slot()!=(frame&1u))return 41;
        setFloat(p,"Jitter.Offset.X",step.jitterX);
        setFloat(p,"Jitter.Offset.Y",step.jitterY);
        p->Set("Reset",unsigned(step.reset));

    } else p->Set("Reset",unsigned(frame==0||frame==4||resetAll));
    dispatches=0;
    NG(EvaluateFeature(cmd, handle, p, nullptr));
    for (auto m : mapped) {
        if (!frame) snapshot(m.first);
        else {
            auto value=m.second;
            auto &prev=previous.at(m.first);
            auto *ptr=static_cast<const unsigned char*>(value.data);
            if(prev.size()!=value.size) return 10;
            size_t first=0,end=value.size;
            while(first<end&&ptr[first]==prev[first])++first;
            while(end>first&&ptr[end-1]==prev[end-1])--end;
            if(first<end){
                first &= ~size_t(3);
                end=(end+3)&~size_t(3);
                if(end>value.size)return 10;
                emit("patch",id(m.first),first,end-first,save(ptr+first,end-first));
                memcpy(prev.data()+first,ptr+first,end-first);
            }
        }
        if(!frame&&sequence){
            auto *ptr=static_cast<const unsigned char*>(m.second.data);
            previous[m.first].assign(ptr,ptr+m.second.size);
        }
    }
    printf("dispatches %d\n", dispatches);
    vkCmdPipelineBarrier(cmd, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, 0, 1,
                         &fence, 0, nullptr, 0, nullptr);
    auto reg = region(W, H);
    vkCmdCopyImageToBuffer(cmd, res[3].Resource.ImageViewInfo.Image, VK_IMAGE_LAYOUT_GENERAL, output.buffer, 1,
                           &reg);
    VK(vkEndCommandBuffer(cmd));
    VkSubmitInfo submit{VK_STRUCTURE_TYPE_SUBMIT_INFO};
    submit.commandBufferCount = 1;
    submit.pCommandBuffers = &cmd;
    VK(vkQueueSubmit(queue, 1, &submit, VK_NULL_HANDLE));
    VK(vkQueueWaitIdle(queue));
    if((gap||continuous) && !history.commit(step))return 42;
    if(!result.write((char *)output.words, W * H * 8))return 11;
    }
}
