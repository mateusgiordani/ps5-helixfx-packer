// SPDX-License-Identifier: GPL-3.0-only
// Host-visible transfer buffer and deterministic HDR test pattern.
struct TestBuffer {
 uint64_t allocationBytes{};
 VkBuffer buffer{};
 VkDeviceMemory memory{};
 uint16_t *words{};
 bool init(VkDevice dev,const VkPhysicalDeviceMemoryProperties &props,unsigned size){
  VkBufferCreateInfo ci{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
  ci.size=size;ci.usage=VK_BUFFER_USAGE_TRANSFER_SRC_BIT|VK_BUFFER_USAGE_TRANSFER_DST_BIT;
  if(vkCreateBuffer(dev,&ci,nullptr,&buffer))return false;
  VkMemoryRequirements req;vkGetBufferMemoryRequirements(dev,buffer,&req);
  allocationBytes=req.size;
  VkMemoryAllocateInfo ai{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO};ai.allocationSize=req.size;
  unsigned flags=VK_MEMORY_PROPERTY_HOST_COHERENT_BIT|VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT;
  for(unsigned i=0;i<props.memoryTypeCount;i++){
   if(!(req.memoryTypeBits&(1u<<i))||(props.memoryTypes[i].propertyFlags&flags)!=flags)continue;
   ai.memoryTypeIndex=i;
   return !vkAllocateMemory(dev,&ai,nullptr,&memory)&&!vkBindBufferMemory(dev,buffer,memory,0)
       &&!vkMapMemory(dev,memory,0,size,0,(void**)&words);
  }
  return false;
 }
 void pattern(unsigned w,unsigned h,unsigned phase=0){
  for(unsigned y=0;y<h;++y)for(unsigned x=0;x<w;++x){
   auto p=words+4*(y*w+x);
   p[0]=(((x+phase*3)/13+y/9)&1)?0x3c00:0x3000;
   p[1]=0x3400+x*2048/w;p[2]=0x3000+y*3072/h;p[3]=0x3c00;
  }
 }
};
static VkBufferImageCopy region(unsigned w,unsigned h){
 VkBufferImageCopy r{};r.imageSubresource={VK_IMAGE_ASPECT_COLOR_BIT,0,0,1};r.imageExtent={w,h,1};return r;
}
