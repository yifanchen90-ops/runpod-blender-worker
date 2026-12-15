"""在 Blender 内执行的渲染驱动脚本。

由 handler.py 通过环境变量传入参数：
  USER_SCRIPT     用户/Agent 提供的 bpy 脚本路径（只负责建场景，不负责出片）
  RENDER_ENGINE   CYCLES | BLENDER_EEVEE_NEXT
  RENDER_DEVICE   OPTIX | CUDA | NONE
  RENDER_SAMPLES  采样数
  RENDER_RES_X/Y  分辨率
  RENDER_OUT      输出路径前缀，Blender 会补成 frame_0001.png
  RENDER_START/END/STEP  帧区间

这样切分的好处：Agent 只需要写"怎么把场景搭出来"，渲染参数和帧区间由平台侧统一控制，
同一份场景脚本可以被拆成多个帧区间任务并行跑。
"""

import os
import runpy

import bpy

user_script = os.environ["USER_SCRIPT"]
runpy.run_path(user_script, run_name="__main__")

scene = bpy.context.scene
engine = os.environ.get("RENDER_ENGINE", "CYCLES")
scene.render.engine = engine

if engine == "CYCLES":
    device = os.environ.get("RENDER_DEVICE", "OPTIX")
    if device != "NONE":
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = device
        prefs.get_devices()
        for dev in prefs.devices:
            dev.use = True
        scene.cycles.device = "GPU"
    scene.cycles.samples = int(os.environ.get("RENDER_SAMPLES", "32"))
    scene.cycles.use_denoising = os.environ.get("RENDER_DENOISE", "1") == "1"

scene.render.resolution_x = int(os.environ.get("RENDER_RES_X", "1280"))
scene.render.resolution_y = int(os.environ.get("RENDER_RES_Y", "720"))
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = os.environ.get("RENDER_FORMAT", "PNG")
scene.render.filepath = os.environ["RENDER_OUT"]
scene.render.use_file_extension = True

scene.frame_start = int(os.environ.get("RENDER_START", "1"))
scene.frame_end = int(os.environ.get("RENDER_END", "1"))
scene.frame_step = int(os.environ.get("RENDER_STEP", "1"))

bpy.ops.render.render(animation=True)
