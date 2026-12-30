/** 浏览器本地解码，统一缩小并重编码。原视频、声音和图片元数据不随请求上传。 */
async function capture(source: HTMLVideoElement | ImageBitmap) {
  const [w, h] = source instanceof HTMLVideoElement
    ? [source.videoWidth, source.videoHeight] : [source.width, source.height];
  if (!w || !h) throw Error("画面尺寸无效");
  const scale = Math.min(1, 1280 / Math.max(w, h));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(w * scale));
  canvas.height = Math.max(1, Math.round(h * scale));
  const ctx = canvas.getContext("2d");
  if (!ctx) throw Error("浏览器不支持画面提取");
  ctx.fillStyle = "white";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
  return new Promise<Blob>((resolve, reject) => {
    canvas.toBlob(blob => blob && blob.size <= 1024 ** 2
      ? resolve(blob) : reject(Error("画面过大，请裁剪后重试")), "image/jpeg", 0.82);
  });
}

// 在设置 src 或 currentTime 之前监听事件，避免小文件瞬间完成而错过通知。
function waitFor(video: HTMLVideoElement, event: string) {
  return new Promise<void>((resolve, reject) => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    const timer = window.setTimeout(() => finish(false), 12000);
    function finish(ok: boolean) {
      controller.abort();
      window.clearTimeout(timer);
      if (ok) resolve();
      else reject(Error("视频解码失败，请使用浏览器支持的 MP4 或 WebM"));
    }
    video.addEventListener(event, () => finish(true), options);
    video.addEventListener("error", () => finish(false), options);
  });
}

export async function extractFrames(file: File): Promise<Blob[]> {
  if (file.size > 50 * 1024 ** 2) throw Error("附件不能超过 50 MiB");
  if (["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
    const image = await createImageBitmap(file);
    try { return [await capture(image)]; } finally { image.close(); }
  }
  if (!["video/mp4", "video/webm"].includes(file.type)) throw Error("不支持的附件类型");
  const video = document.createElement("video");
  const url = URL.createObjectURL(file);
  try {
    video.muted = true;
    video.preload = "auto";
    const ready = waitFor(video, "loadedmetadata");
    video.src = url;
    await ready;
    if (!Number.isFinite(video.duration) || video.duration <= 0 || video.duration > 120)
      throw Error("请选择 2 分钟以内的视频");
    // 取各时间段中点，避开结尾黑帧。只代表采样瞬间，不能证明连续动作。
    const frames: Blob[] = [];
    const count = Math.min(6, Math.ceil(video.duration * 2));
    for (let i = 0; i < count; i++) {
      const ready = waitFor(video, "seeked");
      video.currentTime = video.duration * (i + 0.5) / count;
      await ready;
      frames.push(await capture(video));
    }
    return frames;
  } finally {
    video.removeAttribute("src");
    video.load();
    URL.revokeObjectURL(url);
  }
}

