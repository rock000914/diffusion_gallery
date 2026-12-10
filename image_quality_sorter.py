"""AI画像評価ワーカー（aesthetic-shadow 系 ViT 分類器）。

[v2.43.54] V44 M31 で復活。本モジュールは従来 __pycache__ にだけ残っていた
ものを、png_viewer 側の利用インターフェース（QualityWorker のシグナル・
キャッシュファイル共有）に合わせて再実装したもの。

- モデル候補を順に試み、取得できたものを使う（[model_try]/[model_ok] を記録）。
- 結果は共有キャッシュ quality_cache.json へ書き戻す（png_viewer の
  _reload_quality_cache が終了時に読み直す）。
- 判定ラベル: hq かつ score 0.5 以上 → "high"、lq かつ score 0.5 以上 →
  "low"、それ以外 → "mid"（ヘルプ文の規則どおり）。
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal

try:
    import torch
    from transformers import AutoImageProcessor, AutoModelForImageClassification
    HAS_TRANSFORMERS = True
except Exception:  # pragma: no cover - 欠落環境
    torch = None  # type: ignore[assignment]
    HAS_TRANSFORMERS = False

MODEL_CANDIDATES = [
    "shadowlilac/aesthetic-shadow-v2",
    "NeoChen1024/aesthetic-shadow-v2-backup",
    "Disty0/aesthetic-shadow-v2",
    "shadowlilac/aesthetic-shadow",
]

QUALITY_CACHE_FILE = (
    Path(os.environ.get("APPDATA", Path.home())) / "AIVideoManager" / "quality_cache.json"
)

_PROFILES = {
    # profile: (batch_size, use_fp16_on_cuda)
    "auto": (8, True),
    "eco": (1, False),
    "standard": (8, True),
    "fast": (16, True),
    "max": (32, True),
}


def _label_for(pred_label: str, prob: float) -> str:
    if prob < 0.5:
        return "mid"
    if pred_label == "hq":
        return "high"
    if pred_label == "lq":
        return "low"
    return "mid"


def _write_cache(data: dict) -> None:
    try:
        QUALITY_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(QUALITY_CACHE_FILE.parent), suffix=".tmp.json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, QUALITY_CACHE_FILE)
    except OSError:
        pass


class QualityWorker(QThread):
    progress = Signal(int, int, str)
    result_ready = Signal(str, float, str)
    finished_scan = Signal(bool)   # cancelled
    failed = Signal(str)

    def __init__(self, paths, cache_snapshot, device_name="cpu", force=False,
                 profile="auto", parent=None):
        super().__init__(parent)
        self._paths = list(paths)
        self._cache = dict(cache_snapshot or {})
        self._device_name = str(device_name or "cpu")
        self._force = bool(force)
        self._profile = profile if profile in _PROFILES else "auto"
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        total = len(self._paths)
        if not HAS_TRANSFORMERS:
            self.failed.emit("transformers が見つかりません。\n\n"
                             "python -m pip install transformers")
            return
        merged = dict(self._cache)
        pending = []
        done = 0
        # まずキャッシュ利用分を振り分け、全件キャッシュならモデルを読まない。
        for path in self._paths:
            if self._cancelled:
                break
            if not self._force:
                cached = self._cache.get(path)
                if isinstance(cached, dict) and cached.get("label") in ("high", "mid", "low"):
                    try:
                        score = float(cached.get("score", 0.0))
                    except (TypeError, ValueError):
                        score = 0.0
                    merged[path] = {"score": score, "label": str(cached["label"])}
                    self.result_ready.emit(path, score, str(cached["label"]))
                    done += 1
                    self.progress.emit(done, total, "AI判定")
                    continue
            pending.append(path)
        if self._cancelled:
            _write_cache(merged)
            self.finished_scan.emit(True)
            return
        if pending:
            self.progress.emit(done, total, "読み込み")
            try:
                processor, model, device = self._load_model()
            except Exception as exc:
                if not self._cancelled:
                    self.failed.emit(f"モデルの読み込みに失敗しました: {exc}")
                return
            batch_size, _use_fp16 = _PROFILES[self._profile]
            batch = []
            for path in pending:
                if self._cancelled:
                    break
                batch.append(path)
                if len(batch) >= batch_size:
                    done += self._run_batch(batch, processor, model, device, merged, done, total)
                    batch = []
            if batch and not self._cancelled:
                done += self._run_batch(batch, processor, model, device, merged, done, total)
        _write_cache(merged)
        self.finished_scan.emit(bool(self._cancelled))

    def _run_batch(self, batch, processor, model, device, merged, done_before, total):
        from PIL import Image as _Image
        images = []
        valid_paths = []
        for path in batch:
            if self._cancelled:
                break
            try:
                with _Image.open(path) as im:
                    images.append(im.convert("RGB").copy())
                valid_paths.append(path)
            except Exception:
                continue
        if images:
            try:
                inputs = processor(images=images, return_tensors="pt")
                inputs = {k: v.to(device) for k, v in inputs.items()}
                with torch.no_grad():
                    logits = model(**inputs).logits
                probs = torch.softmax(logits.float(), dim=-1)
                id2label = {int(k): str(v) for k, v in model.config.id2label.items()}
                for i, path in enumerate(valid_paths):
                    prob_vec = probs[i]
                    idx = int(torch.argmax(prob_vec).item())
                    prob = float(prob_vec[idx].item())
                    label = _label_for(id2label.get(idx, ""), prob)
                    merged[path] = {"score": prob, "label": label}
                    self.result_ready.emit(path, prob, label)
            except Exception:
                # バッチ失敗時は1枚ずつに落とす（壊れた1枚で全体を止めない）
                for path, image in zip(valid_paths, images):
                    if self._cancelled:
                        break
                    try:
                        inputs = processor(images=[image], return_tensors="pt")
                        inputs = {k: v.to(device) for k, v in inputs.items()}
                        with torch.no_grad():
                            logits = model(**inputs).logits
                        probs = torch.softmax(logits.float(), dim=-1)
                        idx = int(torch.argmax(probs[0]).item())
                        prob = float(probs[0][idx].item())
                        id2label = {int(k): str(v) for k, v in model.config.id2label.items()}
                        label = _label_for(id2label.get(idx, ""), prob)
                        merged[path] = {"score": prob, "label": label}
                        self.result_ready.emit(path, prob, label)
                    except Exception:
                        continue
        processed = done_before + len(valid_paths) + (len(batch) - len(valid_paths))
        self.progress.emit(min(total, processed), total, "AI判定")
        return len(batch)

    def _load_model(self):
        errors = []
        use_fp16 = (
            self._device_name == "cuda"
            and torch.cuda.is_available()
            and _PROFILES[self._profile][1]
        )
        device = torch.device("cuda" if (self._device_name == "cuda"
                                         and torch.cuda.is_available()) else "cpu")
        dtype = torch.float16 if use_fp16 else torch.float32
        for model_name in MODEL_CANDIDATES:
            if self._cancelled:
                raise RuntimeError("cancelled")
            print(f"[model_try] {model_name} device={device} dtype={dtype} profile={self._profile}")
            try:
                processor = AutoImageProcessor.from_pretrained(model_name)
                model = AutoModelForImageClassification.from_pretrained(
                    model_name, torch_dtype=dtype)
                model.to(device)
                model.eval()
                print(f"[model_ok] {model_name}")
                return processor, model, device
            except Exception as exc:
                errors.append(f"{model_name}: {exc}")
                continue
        raise RuntimeError("利用可能なモデルを取得できませんでした。\n"
                           + "\n".join(errors[-3:]))
