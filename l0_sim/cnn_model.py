from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import random
from typing import Any

import numpy as np


FEATURE_KEYS = (
    "rms",
    "crest_factor",
    "kurtosis",
    "order_0_5x_amp",
    "order_1_0x_amp",
    "order_2_0x_amp",
)


@dataclass(frozen=True)
class CompactCNNConfig:
    """Compact 1D-CNN configuration for mechanical window pattern classification."""

    seq_len: int = 4
    num_classes: int = 3  # 0: nominal_order, 1: elevated_1x_order, 2: impulsive_high_kurtosis
    conv1_channels: int = 8
    conv2_channels: int = 16
    kernel_size: int = 2
    learning_rate: float = 0.02
    epochs: int = 40
    batch_size: int = 4
    random_seed: int = 42


def _label_mechanical_window(row: dict[str, Any]) -> int:
    """Derive deterministic experimental signal-pattern class from window features."""
    cf = float(row.get("crest_factor") or 0.0)
    kurt = float(row.get("kurtosis") or 0.0)
    o1 = float(row.get("order_1_0x_amp") or 0.0)
    o05 = float(row.get("order_0_5x_amp") or 0.0)
    if kurt >= 4.0 or cf >= 4.0:
        return 2
    if o1 >= max(0.35, 1.5 * o05):
        return 1
    return 0


def build_sequence_samples(
    mechanical_rows: list[dict[str, Any]],
    allowed_lineages: set[str],
    *,
    seq_len: int = 4,
) -> tuple[np.ndarray, np.ndarray]:
    """Build (N, C_in, seq_len) feature sequences and class labels for given lineages."""
    by_lineage: dict[str, list[dict[str, Any]]] = {}
    for r in mechanical_rows:
        lid = str(r.get("lineage_id", ""))
        if lid in allowed_lineages:
            by_lineage.setdefault(lid, []).append(r)

    x_list: list[np.ndarray] = []
    y_list: list[int] = []

    for lid in sorted(by_lineage.keys()):
        rows = sorted(by_lineage[lid], key=lambda item: int(item.get("window_index", 0)))
        if not rows:
            continue
        feats_per_row: list[list[float]] = []
        labels_per_row: list[int] = []
        for r in rows:
            vec = [float(r.get(k) if r.get(k) is not None else 0.0) for k in FEATURE_KEYS]
            vec = [v if math.isfinite(v) else 0.0 for v in vec]
            feats_per_row.append(vec)
            labels_per_row.append(_label_mechanical_window(r))

        # Pad front if a lineage has fewer windows than seq_len
        while len(feats_per_row) < seq_len:
            feats_per_row.insert(0, list(feats_per_row[0]))
            labels_per_row.insert(0, labels_per_row[0])

        for end_idx in range(seq_len - 1, len(feats_per_row)):
            win = feats_per_row[end_idx - seq_len + 1 : end_idx + 1]
            # Shape: (C_in, seq_len)
            arr = np.asarray(win, dtype=np.float64).T
            x_list.append(arr)
            y_list.append(labels_per_row[end_idx])

    if not x_list:
        return np.zeros((0, len(FEATURE_KEYS), seq_len), dtype=np.float64), np.zeros((0,), dtype=np.int64)

    return np.stack(x_list, axis=0), np.asarray(y_list, dtype=np.int64)


def _conv1d_forward(x: np.ndarray, w: np.ndarray, b: np.ndarray) -> np.ndarray:
    """
    x: (N, C_in, L), w: (C_out, C_in, K), b: (C_out,)
    Returns out: (N, C_out, L - K + 1)
    """
    n, c_in, length = x.shape
    c_out, _, k_len = w.shape
    out_len = length - k_len + 1
    out = np.zeros((n, c_out, out_len), dtype=np.float64)
    for t in range(out_len):
        patch = x[:, :, t : t + k_len]  # (N, C_in, K)
        # sum over c_in and k_len -> (N, C_out)
        out[:, :, t] = np.einsum("nck,ock->no", patch, w) + b[None, :]
    return out


def _conv1d_backward(
    x: np.ndarray,
    w: np.ndarray,
    grad_out: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Compute gradients w.r.t. w, b, and x for valid 1D convolution."""
    n, c_in, length = x.shape
    c_out, _, k_len = w.shape
    out_len = grad_out.shape[2]

    grad_w = np.zeros_like(w)
    grad_b = np.sum(grad_out, axis=(0, 2))
    grad_x = np.zeros_like(x)

    for t in range(out_len):
        patch = x[:, :, t : t + k_len]  # (N, C_in, K)
        g_t = grad_out[:, :, t]  # (N, C_out)
        grad_w += np.einsum("no,nck->ock", g_t, patch)
        grad_x[:, :, t : t + k_len] += np.einsum("no,ock->nck", g_t, w)

    return grad_w, grad_b, grad_x


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=1, keepdims=True)
    exps = np.exp(shifted)
    return exps / np.sum(exps, axis=1, keepdims=True)


class CompactMechanicalCNN:
    """Compact 2-layer 1D-CNN + linear head with clean NumPy training and inference."""

    def __init__(self, cfg: CompactCNNConfig, in_channels: int = len(FEATURE_KEYS)) -> None:
        self.cfg = cfg
        self.in_channels = in_channels
        rng = np.random.default_rng(cfg.random_seed)

        l1 = cfg.seq_len - cfg.kernel_size + 1
        l2 = l1 - cfg.kernel_size + 1
        if l2 < 1:
            raise ValueError("seq_len is too small for two conv layers with given kernel_size")

        self.w1 = rng.normal(0.0, 0.25, size=(cfg.conv1_channels, in_channels, cfg.kernel_size))
        self.b1 = np.zeros((cfg.conv1_channels,), dtype=np.float64)

        self.w2 = rng.normal(0.0, 0.25, size=(cfg.conv2_channels, cfg.conv1_channels, cfg.kernel_size))
        self.b2 = np.zeros((cfg.conv2_channels,), dtype=np.float64)

        flat_dim = cfg.conv2_channels * l2
        self.w_fc = rng.normal(0.0, 0.25, size=(flat_dim, cfg.num_classes))
        self.b_fc = np.zeros((cfg.num_classes,), dtype=np.float64)

        self.feat_mean = np.zeros((1, in_channels, 1), dtype=np.float64)
        self.feat_std = np.ones((1, in_channels, 1), dtype=np.float64)

    def fit_normalizer(self, x_train: np.ndarray) -> None:
        if x_train.shape[0] == 0:
            return
        self.feat_mean = np.mean(x_train, axis=(0, 2), keepdims=True)
        std = np.std(x_train, axis=(0, 2), keepdims=True)
        self.feat_std = np.where(std > 1e-8, std, 1.0)

    def _normalize(self, x: np.ndarray) -> np.ndarray:
        return (x - self.feat_mean) / self.feat_std

    def forward_with_cache(self, x_raw: np.ndarray) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        x = self._normalize(x_raw)
        z1 = _conv1d_forward(x, self.w1, self.b1)
        a1 = np.maximum(0.0, z1)

        z2 = _conv1d_forward(a1, self.w2, self.b2)
        a2 = np.maximum(0.0, z2)

        n = x.shape[0]
        flat = a2.reshape(n, -1)
        logits = flat @ self.w_fc + self.b_fc[None, :]
        probs = _softmax(logits)

        cache = {
            "x": x,
            "z1": z1,
            "a1": a1,
            "z2": z2,
            "a2": a2,
            "flat": flat,
            "probs": probs,
        }
        return probs, cache

    def train(self, x_train: np.ndarray, y_train: np.ndarray) -> dict[str, Any]:
        if x_train.shape[0] == 0:
            return {"epochs": 0, "final_loss": None, "train_accuracy": None}

        self.fit_normalizer(x_train)
        py_rng = random.Random(self.cfg.random_seed)
        n_samples = x_train.shape[0]
        last_loss = 0.0

        for _ in range(self.cfg.epochs):
            indices = list(range(n_samples))
            py_rng.shuffle(indices)

            epoch_loss = 0.0
            for start in range(0, n_samples, self.cfg.batch_size):
                batch_idx = indices[start : start + self.cfg.batch_size]
                xb = x_train[batch_idx]
                yb = y_train[batch_idx]
                bsz = xb.shape[0]

                probs, cache = self.forward_with_cache(xb)
                eps = 1e-12
                correct_probs = probs[np.arange(bsz), yb]
                loss = float(-np.mean(np.log(np.clip(correct_probs, eps, 1.0))))
                epoch_loss += loss * bsz

                grad_logits = probs.copy()
                grad_logits[np.arange(bsz), yb] -= 1.0
                grad_logits /= float(bsz)

                grad_w_fc = cache["flat"].T @ grad_logits
                grad_b_fc = np.sum(grad_logits, axis=0)
                grad_flat = grad_logits @ self.w_fc.T
                grad_a2 = grad_flat.reshape(cache["a2"].shape)

                grad_z2 = np.where(cache["z2"] > 0.0, grad_a2, 0.0)
                grad_w2, grad_b2, grad_a1 = _conv1d_backward(cache["a1"], self.w2, grad_z2)

                grad_z1 = np.where(cache["z1"] > 0.0, grad_a1, 0.0)
                grad_w1, grad_b1, _ = _conv1d_backward(cache["x"], self.w1, grad_z1)

                lr = self.cfg.learning_rate
                self.w_fc -= lr * grad_w_fc
                self.b_fc -= lr * grad_b_fc
                self.w2 -= lr * grad_w2
                self.b2 -= lr * grad_b2
                self.w1 -= lr * grad_w1
                self.b1 -= lr * grad_b1

            last_loss = epoch_loss / float(n_samples)

        preds = self.predict(x_train)
        acc = float(np.mean(preds == y_train))
        return {
            "epochs": self.cfg.epochs,
            "final_loss": round(last_loss, 6),
            "train_accuracy": round(acc, 4),
            "observational_only": True,
            "physical_engine_validated": False,
        }

    def predict_proba(self, x_raw: np.ndarray) -> np.ndarray:
        if x_raw.shape[0] == 0:
            return np.zeros((0, self.cfg.num_classes), dtype=np.float64)
        probs, _ = self.forward_with_cache(x_raw)
        return probs

    def predict(self, x_raw: np.ndarray) -> np.ndarray:
        probs = self.predict_proba(x_raw)
        if probs.shape[0] == 0:
            return np.zeros((0,), dtype=np.int64)
        return np.argmax(probs, axis=1)

    def save(self, out_dir: Path) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        model_path = out_dir / "compact_cnn_weights.json"
        payload = {
            "model_type": "compact_1d_cnn_numpy",
            "config": {
                "seq_len": self.cfg.seq_len,
                "num_classes": self.cfg.num_classes,
                "conv1_channels": self.cfg.conv1_channels,
                "conv2_channels": self.cfg.conv2_channels,
                "kernel_size": self.cfg.kernel_size,
                "learning_rate": self.cfg.learning_rate,
                "epochs": self.cfg.epochs,
                "batch_size": self.cfg.batch_size,
                "random_seed": self.cfg.random_seed,
            },
            "feature_keys": list(FEATURE_KEYS),
            "feat_mean": self.feat_mean.tolist(),
            "feat_std": self.feat_std.tolist(),
            "w1": self.w1.tolist(),
            "b1": self.b1.tolist(),
            "w2": self.w2.tolist(),
            "b2": self.b2.tolist(),
            "w_fc": self.w_fc.tolist(),
            "b_fc": self.b_fc.tolist(),
            "governance_flags": {
                "observational_only": True,
                "physical_engine_validated": False,
                "control_authority": "NONE",
            },
        }
        model_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return model_path

    @classmethod
    def load(cls, model_path: Path) -> CompactMechanicalCNN:
        data = json.loads(model_path.read_text(encoding="utf-8"))
        cfg = CompactCNNConfig(**data["config"])
        inst = cls(cfg, in_channels=len(data.get("feature_keys", FEATURE_KEYS)))
        inst.feat_mean = np.asarray(data["feat_mean"], dtype=np.float64)
        inst.feat_std = np.asarray(data["feat_std"], dtype=np.float64)
        inst.w1 = np.asarray(data["w1"], dtype=np.float64)
        inst.b1 = np.asarray(data["b1"], dtype=np.float64)
        inst.w2 = np.asarray(data["w2"], dtype=np.float64)
        inst.b2 = np.asarray(data["b2"], dtype=np.float64)
        inst.w_fc = np.asarray(data["w_fc"], dtype=np.float64)
        inst.b_fc = np.asarray(data["b_fc"], dtype=np.float64)
        return inst
