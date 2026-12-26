import os
import re
import sys
from pathlib import Path

_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_ENGLISH_KEEP_RE = re.compile(r"[^A-Za-z0-9 .,!?;:'\"()\[\]{}@#$%&*+\-/=<>_~|]")
_SPACE_COLLAPSE_RE = re.compile(r"[ \t]+")

SUPPORTED_EXT = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}


def resolve_image_paths(patterns):
    import glob

    files = set()
    for pat in patterns:
        expanded = glob.glob(pat, recursive=True)
        if not expanded and os.path.isfile(pat):
            expanded = [pat]
        for p in expanded:
            if os.path.isfile(p) and Path(p).suffix.lower() in SUPPORTED_EXT:
                files.add(os.path.abspath(p))
    return sorted(files)


def extract_english(text):
    if not _ASCII_LETTER_RE.search(text):
        return None
    cleaned = _ENGLISH_KEEP_RE.sub(" ", text)
    return _SPACE_COLLAPSE_RE.sub(" ", cleaned).strip(" ,.;:")


def load_rapidocr():
    """只检查当前解释器的 OCR 依赖和模型，供启动器及首次识别共用。"""
    try:
        if sys.version_info < (3, 13):
            from rapidocr_onnxruntime import RapidOCR

            return RapidOCR, None
        import rapidocr
        from importlib import import_module

        import_module("onnxruntime")
    except ImportError as e:
        raise ImportError(f"缺少 OCR 依赖，请安装 packages/ocr/requirements.txt 中的包（{e}）") from e

    # 3.8.4 内置与旧版相同的 PP-OCRv4 模型。显式指定路径，避免缺失时联网下载。
    models = Path(rapidocr.__file__).parent / "models"
    paths = {
        "Det.model_path": models / "ch_PP-OCRv4_det_mobile.onnx",
        "Cls.model_path": models / "ch_ppocr_mobile_v2.0_cls_mobile.onnx",
        "Rec.model_path": models / "ch_PP-OCRv4_rec_mobile.onnx",
    }
    for path in paths.values():
        if not path.is_file():
            raise FileNotFoundError(f"缺少本地 OCR 模型：{path}，请检查 rapidocr 版本或重新安装")
    return rapidocr.RapidOCR, {key: str(path) for key, path in paths.items()}


def build_engine(use_cuda):
    """在两个版本中都只按调用者的 min_score 过滤置信度。"""
    RapidOCR, models = load_rapidocr()
    if models is not None:
        return RapidOCR(params={
            **models,
            "EngineConfig.onnxruntime.use_cuda": use_cuda,
            # 三个模型各自有线程池。限制单个池的线程数，为桌面和后端留出 CPU。
            "EngineConfig.onnxruntime.intra_op_num_threads": min(os.cpu_count() or 1, 6),
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
            "Global.text_score": 0.0,
            "Global.log_level": "warning",
        })

    return RapidOCR(
        det_use_cuda=use_cuda, cls_use_cuda=use_cuda, rec_use_cuda=use_cuda,
        text_score=0.0,
    )


def recognize_image(engine, image, min_score):
    """识别一张图片。image 可以是图片路径,也可以是 (H, W, 3) 的 numpy 数组(BGR,同 cv2.imread)。"""
    try:
        result = engine(image)
        if isinstance(result, tuple):  # rapidocr-onnxruntime 1.x
            rows, _ = result
            pairs = ((row[1], row[2]) for row in rows or ())
        else:  # rapidocr 3.x，无文本时 txts 和 scores 均为 None
            pairs = zip(result.txts or (), result.scores or (), strict=True)
        lines = []
        for text, score in pairs:
            score = float(score)
            if score >= min_score:
                lines.append((score, str(text).strip()))
    except Exception as exc:
        return [], f"识别失败: {exc}"
    return lines, None


def format_output(lines, keep_mixed):
    if keep_mixed:
        return [text for _, text in lines if _ASCII_LETTER_RE.search(text)]
    return [english for _, text in lines if (english := extract_english(text))]


def main():
    import argparse

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(
        description="多语言 OCR 工具:识别图片中的文字,只提取英文内容"
    )
    parser.add_argument(
        "images", nargs="+", help="图片路径,支持通配符(如 *.jpg、文件夹/**/*.png)"
    )
    parser.add_argument(
        "--min-score", type=float, default=0.5, help="置信度阈值,默认 0.5"
    )
    parser.add_argument(
        "-o", "--output", help="将识别结果保存到指定的 txt 文件"
    )
    parser.add_argument(
        "--keep-mixed",
        action="store_true",
        help="保留含英文的整行原文(含中文),不剥离非英文字符",
    )
    parser.add_argument(
        "--cuda", action="store_true", help="使用 GPU 推理(需安装 CUDA 版 onnxruntime)"
    )
    args = parser.parse_args()

    files = resolve_image_paths(args.images)
    if not files:
        sys.exit("未找到可识别的图片文件,支持的格式: " + ", ".join(sorted(SUPPORTED_EXT)))

    print(f"共 {len(files)} 张图片,开始识别...", file=sys.stderr)
    try:
        engine = build_engine(args.cuda)
    except (ImportError, FileNotFoundError) as e:
        sys.exit(str(e))

    output_lines = []
    for idx, path in enumerate(files, 1):
        print(f"[{idx}/{len(files)}] {path}", file=sys.stderr)
        lines, error = recognize_image(engine, path, args.min_score)
        if error:
            print(f"  {error}", file=sys.stderr)
            continue
        texts = format_output(lines, args.keep_mixed)
        output_lines.append(f"===== {os.path.basename(path)} =====")
        if texts:
            output_lines.extend(texts)
        else:
            output_lines.append("(未识别到英文文本)")

    result = "\n".join(output_lines)
    print(result)

    if args.output:
        Path(args.output).write_text(result + "\n", encoding="utf-8")
        print(f"已保存到 {args.output}", file=sys.stderr)


if __name__ == "__main__":
    main()
