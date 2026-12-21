"""Local mechanical sheets. No URL resolution, PDF text scraping or raster guesswork."""

import shutil
import subprocess
import zlib
from dataclasses import dataclass
from pathlib import Path

from ..core.revision_meta import sha256
from .store import StalePlan, local_path

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_PIXELS = 20_000_000
PDF_MAX_EDGE = 1200


def _png_size(raw):
    """Require a single intact sequence of chunks before accepting a source page."""
    start, pixels, size = 8, 0, None
    while start + 12 <= len(raw):
        length = int.from_bytes(raw[start : start + 4], "big")
        tag = raw[start + 4 : start + 8]
        end = start + 8 + length
        if end + 4 > len(raw) or zlib.crc32(raw[start + 4 : end]) != int.from_bytes(
            raw[end : end + 4], "big"
        ):
            raise ValueError("PNG 图片数据不完整或校验失败")
        if tag == b"IHDR":
            if start != 8 or length != 13:
                raise ValueError("PNG 图片头不完整或重复")
            size = tuple(int.from_bytes(raw[i : i + 4], "big") for i in (16, 20))
        elif tag in (b"acTL", b"fcTL", b"fdAT"):
            raise ValueError("只接受单帧尺寸图，请导出对应静态页")
        elif tag == b"IDAT":
            pixels += length
        elif tag == b"IEND":
            if size and pixels and not length and end + 4 == len(raw):
                return size
            break
        start = end + 4
    raise ValueError("请选择完整的静态 PNG 图片")


def _jpeg_size(raw):
    i = 2
    while i + 4 < len(raw):
        if raw[i] != 255:
            break
        if raw[i + 1] == 255:
            i += 1
            continue
        marker = raw[i + 1]
        if marker in (0xDA, 0xD9):
            break
        size = int.from_bytes(raw[i + 2 : i + 4], "big")
        if size < 2 or i + 2 + size > len(raw):
            break
        if marker in (0xC0, 0xC1, 0xC2) and size >= 8:
            return int.from_bytes(raw[i + 7 : i + 9], "big"), int.from_bytes(
                raw[i + 5 : i + 7], "big"
            )
        i += 2 + size
    raise ValueError("无法核实 JPEG 尺寸")


def raster_info(raw):
    if raw.startswith(b"\x89PNG\r\n\x1a\n") and raw[12:16] == b"IHDR":
        mime = "image/png"
        width, height = _png_size(raw)
    elif raw.startswith(b"\xff\xd8\xff") and raw.endswith(b"\xff\xd9"):
        mime = "image/jpeg"
        width, height = _jpeg_size(raw)
    else:
        raise ValueError("需要完整的 PNG 或 JPG 图片")
    if min(width, height) < 1 or max(width, height) > 12000 or width * height > MAX_PIXELS:
        raise ValueError("图片尺寸无效或超过 2000 万像素，请在本机裁切关键标注")
    return mime, width, height


def render_pdf(raw, page, *, jpeg=False):
    exe = shutil.which("pdftoppm")
    if not exe:
        raise ValueError("缺少本机 pdftoppm，请选 PNG/JPG 或手工录入，未尝试联网")
    if type(page) is not int or not 1 <= page <= 10000:
        raise ValueError("请输入有效页码，从 1 开始")
    try:
        result = subprocess.run(
            [
                str(local_path(exe)),
                "-f",
                str(page),
                "-l",
                str(page),
                "-scale-to",
                str(PDF_MAX_EDGE),
                "-singlefile",
                "-jpeg" if jpeg else "-png",
                "-",
            ],
            input=raw,
            capture_output=True,
            timeout=25,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("本机 PDF 渲染程序不可用或选页超时，请核对文件或改用图片") from exc
    if result.returncode or not result.stdout:
        raise ValueError(f"PDF 第 {page} 页无法读取，请检查页码、加密状态或另选图片")
    raster_info(result.stdout)
    return result.stdout


@dataclass(frozen=True)
class SourcePage:
    name: str
    page: int
    file_hash: str
    image: bytes
    mime: str
    width: int
    height: int
    path: str = ""

    @property
    def image_hash(self):
        return sha256(self.image)

    def descriptor(self):
        return {
            "name": self.name,
            "page": self.page,
            "sha256": self.file_hash,
            "image_sha256": self.image_hash,
            "mime": self.mime,
            "width": self.width,
            "height": self.height,
        }

    @classmethod
    def decode(cls, name, raw, page=1):
        if (
            not isinstance(name, str)
            or not 0 < len(name) <= 180
            or any(ch in name for ch in "/\\:\x00")
        ):
            raise ValueError("请选择本地文件名")
        if type(page) is not int or page < 1:
            raise ValueError("图片或 PDF 页码须为正整数")
        if not 0 < len(raw) <= MAX_FILE_BYTES:
            raise ValueError("请使用小于等于 16 MiB 的非空本地图纸")
        ext = Path(name).suffix.lower()
        if ext == ".pdf" and raw.startswith(b"%PDF-"):
            image = render_pdf(raw, page)
        elif ext in {".jpg", ".jpeg", ".png"} and page == 1:
            image = raw
        else:
            raise ValueError("仅支持 PDF 选页或 PNG、JPG 单页图")
        mime, width, height = raster_info(image)
        if ext != ".pdf" and (ext == ".png") != (mime == "image/png"):
            raise ValueError("图片内容与扩展名不一致")
        return cls(name, page, sha256(raw), image, mime, width, height)

    @classmethod
    def read(cls, path, page=1):
        p = local_path(path)
        if not p.is_file() or p.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("本地图纸需要是 16 MiB 以内的文件")
        raw = p.read_bytes()
        sheet = cls.decode(p.name, raw, page)
        return cls(**{**vars(sheet), "path": str(p)})

    def check(self, record):
        if (self.file_hash, self.page, self.image_hash) != (
            record.sha256,
            record.page,
            record.image_sha256,
        ):
            raise StalePlan("尺寸记录所引页码或图纸摘要不一致，请重新核对。")
