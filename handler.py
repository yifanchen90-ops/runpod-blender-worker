"""RunPod Serverless worker：在 handler 里用 subprocess 调 Blender 做离线渲染。

RunPod 的 worker 契约固定为常驻进程 + `def handler(job)`，没有"跑完退出、退出码即状态"
的进程式入口。所以这里在 handler 内部包一层 subprocess：真正的渲染进程跑完退出，
退出码由本 handler 转成 job 状态（非 0 抛异常 -> job FAILED）。

input 字段：
  script        bpy 脚本源码（只负责建场景；渲染参数与帧区间由平台侧 driver 统一控制）
  blend_url     可选，.blend 工程下载地址（与 script 二选一或同时提供）
  start/end/step  帧区间，默认 1/1/1
  samples       采样数，默认 32
  resolution    [w, h]，默认 [1280, 720]
  engine        CYCLES | BLENDER_EEVEE_NEXT，默认 CYCLES
  device        OPTIX | CUDA | NONE，默认 OPTIX
  format        PNG | EXR，默认 PNG
  return_preview  是否回传首帧 base64（<= 4MB 才回传），默认 true
  s3            可选 {endpoint_url, bucket, prefix, access_key, secret_key, public_base}
  timeout       subprocess 超时秒数，默认 3600

注意：/run 载荷上限 10MB、结果保留 30 分钟，4K 多帧必须走 s3，只回链接。
"""

import base64
import glob
import os
import shutil
import subprocess
import time
import urllib.request
import uuid

import runpod

WORK_ROOT = "/tmp/render"
DRIVER = "/app/driver.py"
MAX_PREVIEW_BYTES = 4 * 1024 * 1024
LOG_TAIL = 4000


def _download(url, dest):
    with urllib.request.urlopen(url, timeout=600) as resp, open(dest, "wb") as f:
        shutil.copyfileobj(resp, f)


def _upload_s3(cfg, files):
    import boto3

    client = boto3.client(
        "s3",
        endpoint_url=cfg.get("endpoint_url"),
        aws_access_key_id=cfg.get("access_key"),
        aws_secret_access_key=cfg.get("secret_key"),
    )
    prefix = cfg.get("prefix", "renders").strip("/")
    out = []
    for path in files:
        key = f"{prefix}/{os.path.basename(path)}"
        client.upload_file(path, cfg["bucket"], key)
        base = cfg.get("public_base")
        out.append({"key": key, "url": f"{base.rstrip('/')}/{key}" if base else None})
    return out


def handler(job):
    inp = job.get("input") or {}
    if not inp.get("script") and not inp.get("blend_url"):
        # 构建阶段的 Testing 步骤可能发一个默认 input（如 {"prompt": "Hello World"}）。
        # 这类请求没有渲染参数，返回就绪信息而不是抛异常，避免构建被判失败。
        render_keys = ("start", "end", "step", "samples", "resolution", "engine", "device")
        if not any(k in inp for k in render_keys):
            return {
                "status": "ready",
                "message": "blender render worker ready; provide input.script or input.blend_url",
            }
        raise ValueError("input.script 与 input.blend_url 至少提供一个")

    job_dir = os.path.join(WORK_ROOT, uuid.uuid4().hex)
    os.makedirs(job_dir, exist_ok=True)

    script_path = os.path.join(job_dir, "scene.py")
    if inp.get("script"):
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(inp["script"])
    else:
        # 只有 .blend 时给一个空脚本，场景完全由工程文件提供
        open(script_path, "w", encoding="utf-8").close()

    cmd = ["blender", "-b"]
    if inp.get("blend_url"):
        blend_path = os.path.join(job_dir, "scene.blend")
        _download(inp["blend_url"], blend_path)
        cmd.append(blend_path)
    cmd += ["-P", DRIVER]

    res = inp.get("resolution") or [1280, 720]
    env = dict(os.environ)
    env.update(
        {
            "USER_SCRIPT": script_path,
            "RENDER_ENGINE": inp.get("engine", "CYCLES"),
            "RENDER_DEVICE": inp.get("device", "OPTIX"),
            "RENDER_SAMPLES": str(inp.get("samples", 32)),
            "RENDER_RES_X": str(res[0]),
            "RENDER_RES_Y": str(res[1]),
            "RENDER_FORMAT": inp.get("format", "PNG"),
            "RENDER_OUT": os.path.join(job_dir, "frame_"),
            "RENDER_START": str(inp.get("start", 1)),
            "RENDER_END": str(inp.get("end", 1)),
            "RENDER_STEP": str(inp.get("step", 1)),
        }
    )

    started = time.time()
    proc = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        timeout=int(inp.get("timeout", 3600)),
    )
    elapsed = round(time.time() - started, 2)

    frames = sorted(glob.glob(os.path.join(job_dir, "frame_*")))
    result = {
        "exit_code": proc.returncode,
        "render_seconds": elapsed,
        "frame_count": len(frames),
        "frames": [
            {"name": os.path.basename(p), "bytes": os.path.getsize(p)} for p in frames
        ],
        "stdout_tail": proc.stdout[-LOG_TAIL:],
        "stderr_tail": proc.stderr[-LOG_TAIL:],
    }

    if proc.returncode != 0:
        raise RuntimeError(
            f"blender exited with {proc.returncode} after {elapsed}s\n"
            f"stdout: {result['stdout_tail']}\nstderr: {result['stderr_tail']}"
        )

    s3_cfg = job.get("s3Config") or inp.get("s3")
    if s3_cfg and frames:
        result["uploaded"] = _upload_s3(s3_cfg, frames)

    if inp.get("return_preview", True) and frames:
        first = frames[0]
        if os.path.getsize(first) <= MAX_PREVIEW_BYTES:
            with open(first, "rb") as f:
                result["preview_b64"] = base64.b64encode(f.read()).decode("ascii")
            result["preview_name"] = os.path.basename(first)
        else:
            result["preview_skipped"] = "首帧超过 4MB，请用 s3 输出后取链接"

    # 渲染任务结束后清空 worker 状态，避免上一个场景的 GPU/内存残留影响下一个任务
    result["refresh_worker"] = True
    return result


runpod.serverless.start({"handler": handler})
