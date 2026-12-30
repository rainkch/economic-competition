"""Read-only ISO Base Media File header check for ordinary, finalized 1080p screen recordings."""
from __future__ import annotations

import argparse
from fractions import Fraction
from pathlib import Path
import struct
import sys


def _read(file, offset, n, end):
    if offset < 0 or n < 0 or offset+n > end:
        raise ValueError("MP4 头信息不完整")
    file.seek(offset)
    data = file.read(n)
    if len(data) != n:
        raise ValueError("文件被截断")
    return data


def _boxes(file, begin, end):
    offset = begin
    count = 0
    while offset < end:
        count += 1
        if count > 20000:
            raise ValueError("容器结构复杂，建议使用播放器或 ffprobe 复查")
        length, tag = struct.unpack(">I4s", _read(file, offset, 8, end))
        head = 8
        if length == 1:
            length = int.from_bytes(_read(file, offset+8, 8, end), "big")
            head = 16
        elif length == 0:
            length = end-offset
        if length < head or offset+length > end:
            raise ValueError("MP4 区段长度异常，可能尚未导出完成")
        yield tag, offset+head, offset+length
        offset += length


def _one(boxes, key):
    for name, pos, end in boxes:
        if key == name:
            return pos, end
    raise ValueError("缺少 "+key.decode("ascii")+"。请先导出为普通 MP4 文件。")


def _version(file, pos, end):
    version = _read(file, pos, 1, end)[0]
    if version not in (0, 1):
        raise ValueError("暂不支持这种 MP4 版本")
    return version


def inspect_mp4(path: Path):
    if path.suffix.lower() != ".mp4":
        raise ValueError("文件后缀应为 .mp4，其他格式请先转换封装")
    length = path.stat().st_size
    with path.open("rb") as f:
        top = list(_boxes(f, 0, length))
        pos, end = _one(top, b"ftyp")
        major = _read(f, pos, 4, end)
        if major in (b"qt  ", b"heic", b"avif") or major.startswith(b"3g"):
            raise ValueError("封装类型与普通 MP4 不符，请重新导出")
        if not any(t == b"mdat" and end > pos for t, pos, end in top):
            raise ValueError("未找到录制内容")
        movie = list(_boxes(f, *_one(top, b"moov")))
        pos, end = _one(movie, b"mvhd")
        version = _version(f, pos, end)
        width = 8 if version else 4
        timescale, ticks = struct.unpack(">IQ" if version else ">II",
                                         _read(f, pos+4+2*width, 4+width, end))
        if not timescale or not ticks or ticks == (1 << (width*8))-1:
            raise ValueError("时长未知，请将分片文件合并并封装成普通 MP4 后重试")
        videos, audio = [], 0
        for tag, start, last in movie:
            if tag != b"trak":
                continue
            track = list(_boxes(f, start, last))
            p, z = _one(_boxes(f, *_one(track, b"mdia")), b"hdlr")
            handler = _read(f, p+8, 4, z)
            if handler == b"soun":
                audio += 1
            if handler == b"vide":
                p, z = _one(track, b"tkhd")
                m = p + (52 if _version(f, p, z) else 40)
                matrix = struct.unpack(">9i", _read(f, m, 36, z))
                x, y = struct.unpack(">II", _read(f, m+36, 8, z))
                if x % 65536 or y % 65536:
                    raise ValueError("视频尺寸包含小数，需在播放器中确认")
                if matrix[0] == matrix[4] == 0 and matrix[1] and matrix[3]:
                    x, y = y, x
                videos.append((x >> 16, y >> 16))
    return Fraction(ticks, timescale), videos, audio


def main():
    parser = argparse.ArgumentParser(description="检查参赛 MP4 文件头，不修改视频。")
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        duration, sizes, audio = inspect_mp4(args.path)
    except (OSError, ValueError) as exc:
        print("无法完成检查。", exc)
        return 2
    time_ok = duration <= 300
    size_ok = sizes == [(1920, 1080)]
    print("成片文件　"+args.path.name)
    print("总时长　%.3f 秒　%s" % (float(duration), "不超过 5 分钟" if time_ok else "超时，需剪短"))
    print("视频轨　", "、".join(f"{x} × {y}" for x, y in sizes) or "未找到",
          "　符合横版 1080p" if size_ok else "　建议重新导出单轨 1920 × 1080")
    print("音频轨　", audio, "　请试听口播" if audio else "　未发现音频轨，请确认口播")
    print("仅核对文件头。请完整播放一次，确认声音、画面和隐私。")
    return 0 if time_ok and size_ok else 1


if __name__ == "__main__":
    sys.exit(main())
