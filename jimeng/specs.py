"""Check the selected media parameters against the plan and the saved Dreamina node."""
from io import BytesIO

from PIL import Image

from dreamina import Problem


FIELDS = {"--ratio": "ratio", "--width": "width", "--height": "height",
          "--resolution": "resolution", "--duration": "durationSeconds", "--background": "background"}
LABELS = {"ratio": "比例", "width": "宽度", "height": "高度", "resolution": "分辨率",
          "durationSeconds": "时长", "background": "背景", "model": "模型", "mode": "参考模式",
          "outputCount": "生成数量"}


def expected_generation(job, options):
    settings = {"model": job["model"], "mode": job["mode"], "outputCount": job["count"]}
    for flag, field in FIELDS.items():
        if flag in options:
            settings[field] = options[flag]
    return settings


def check_fields(actual, expected, stage):
    if not isinstance(actual, dict):
        raise Problem("即梦未返回可核对的生成规格，已停止提交。", 409, "plan_mismatch")
    for key, value in expected.items():
        reported = actual.get(key)
        if key == "resolution" and isinstance(reported, str):
            matches = reported.lower() == value.lower()
        else:
            matches = not isinstance(reported, bool) and reported == value
        if not matches:
            raise Problem(f"即梦{stage}的{LABELS[key]}与画布选择不一致，已停止提交。",
                          409, "plan_mismatch")


def require_ratio(width, height, ratio, index):
    label = "首帧" if index == 0 else "尾帧"
    if type(width) is not int or type(height) is not int or min(width, height) < 1:
        raise Problem(f"无法核对{label}尺寸，请重新选择原图。", 400, "frame_size_unknown")
    a, b = map(int, ratio.split(":"))
    delta = abs(width * b - height * a)
    # Encoders round frame dimensions to integral or even pixel counts.
    if delta > 2 * max(a, b) or delta * 100 > height * a:
        raise Problem(f"{label}为 {width}×{height}，与所选 {ratio} 不符。请换同画幅素材或调整比例。",
                      400, "frame_ratio_mismatch")


def validate_frames(mode, ratio, refs):
    if mode != "first_last_frame":
        return
    for index, ref in enumerate(refs):
        # URL inputs are checked by resource ID after the CLI imports them.
        if not isinstance(ref.data, bytes):
            continue
        try:
            with Image.open(BytesIO(ref.data)) as image:
                width, height = image.size
                if image.getexif().get(274) in (5, 6, 7, 8):
                    width, height = height, width
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            raise Problem("无法读取首尾帧真实尺寸，请重新选择图片。", 400, "frame_size_unknown") from None
        require_ratio(width, height, ratio, index)


def check_uploaded_frames(call, job, resources):
    if job["mode"] != "first_last_frame":
        return
    for index, resource in enumerate(resources):
        info = call("resource", "get", resource, "--project-id", job["project"], timeout=15)
        if (info.get("sourceProjectId") != job["project"] or info.get("resourceId") != resource
                or info.get("type") != "image" or info.get("status") not in ("success", "succeeded", "completed")):
            raise Problem("即梦未能核对原始首尾帧，已停止提交。", 409, "frame_size_unknown")
        image = info.get("image") or {}
        require_ratio(image.get("width"), image.get("height"), job["ratio"], index)


def check_draft(call, job, expected):
    result = call("node", "show", "--node-id", job["node"], "--project-id", job["project"], timeout=20)
    rows = result.get("nodes") or []
    row = rows[0] if len(rows) == 1 else {}
    node = row.get("node") or {}
    if (result.get("projectId") != job["project"] or row.get("result") != "FOUND"
            or node.get("nodeId") != job["node"] or node.get("projectId") != job["project"]
            or node.get("type") != job["kind"] or node.get("status") != "empty" or node.get("resources")):
        raise Problem("即梦草稿已变化或已提交，已停止本次生成。", 409, "draft_changed")
    actual = node.get("generation")
    check_fields(actual, expected, "草稿")
    refs = actual.get("references") or []
    if (len(refs) != len(job["uploads"]) or
            any(r.get("kind") != "resource" or r.get("id") != resource or r.get("type") != kind
                for r, resource, kind in zip(refs, job["uploads"], job["media"], strict=True))):
        raise Problem("即梦草稿的参考素材、类型或顺序与画布不一致，已停止提交。", 409, "draft_changed")
