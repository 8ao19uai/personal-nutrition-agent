"""将上传的图片校验、缩放并重新编码为 JPEG。"""
import io

from PIL import Image, ImageOps

from .errors import InputError


def prepare_photo(raw):
    if not raw or len(raw) > 10 * 1024 * 1024:
        raise InputError("请选择 10 MB 以内的有效照片。")
    try:
        with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > 25_000_000:
                raise InputError("图片像素过多，请压缩到 2500 万像素以内。")
            image.thumbnail((1280, 1280))
            cleaned = ImageOps.exif_transpose(image).convert("RGB")
            output = io.BytesIO()
            cleaned.save(output, "JPEG", quality=88)
            return output.getvalue()
    except (OSError, Image.DecompressionBombError, ValueError, SyntaxError):
        raise InputError("无法读取照片，请重新选择 JPEG、PNG 或 WebP 图片。") from None
