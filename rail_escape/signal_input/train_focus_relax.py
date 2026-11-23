#!/usr/bin/env python3
"""
train_focus_relax.py -- 用多位受試者的資料訓練「專注 (Focus) vs 放鬆 (Relax)」即時分類器

資料夾格式 (與實驗三相同；檔名前綴可以是學號或匿名代號 S01...):
    <dataset>/<subject>/<subject>_1_<round>.txt   # Relax
    <dataset>/<subject>/<subject>_2_<round>.txt   # Focus

流程
  1. 每個檔案切成 5 秒窗 (重疊 60%)，用 bci_core 算 6 維特徵。
  2. 對每種模型做「巢狀」Leave-One-Subject-Out：
       外層：留下一位受試者當測試者
       內層：只用其餘受試者做 GroupKFold 挑超參數 (測試者完全不參與)
     所以回報的準確率不會因為調參而偏樂觀。
  3. 以外層結果最好的模型為「群體模型」，用全部受試者重新挑參數並訓練後存檔。
  4. 另外評估「個人校正」：使用者先錄 k 輪 Relax + k 輪 Focus，
     個人模型 (LR) 與群體模型機率各占 50% 混合。

這裡「即時」指逐窗判斷，不使用 B-1 (B-1 需要整批資料與已知類別比例)。

用法 (在 repo 根目錄；--out / --summary 只寫檔名時，會存到這個資料夾，realtime_focus.py 才找得到)
    python rail_escape/signal_input/train_focus_relax.py --dataset bci_dataset_115-1_anon
    python rail_escape/signal_input/train_focus_relax.py --dataset ... --quick      # 跳過調參 (快很多)
"""
import argparse
import glob
import os
import re
import time
import warnings
from pathlib import Path

import joblib
import numpy as np
from sklearn.discriminant_analysis import LinearDiscriminantAnalysis
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

if __package__:                                   # imported as rail_escape.signal_input.train_focus_relax
    from . import bci_core as core
else:                                             # python rail_escape/signal_input/train_focus_relax.py
    import bci_core as core

HERE = Path(__file__).resolve().parent


def in_this_folder(path):
    """A bare file name is saved next to this script; a path with folders is used as given."""
    p = Path(path)
    return HERE / p if p.parent == Path(".") else p


warnings.filterwarnings("ignore")
SEED = 42
WINDOW_SECONDS = 5.0
OVERLAP_RATIO = 0.6
PERSONAL_C = 1.0          # 個人校正模型 (Logistic Regression) 的 C
BLEND_POP_WEIGHT = 0.5    # 混合時群體模型的權重

# 第一組為預設值；--quick 只用第一組。
GRIDS = {
    "SVM": [dict(C=c, gamma=g) for c in (1.0, 0.1, 10.0) for g in ("scale", 0.01, 0.1)],
    "LR": [dict(C=c) for c in (1.0, 0.01, 0.1, 10.0)],
    "LDA": [dict(shrinkage=s) for s in ("auto", 0.1, 0.5, 0.9)],
    "RF": [dict(n_estimators=200, max_depth=d, min_samples_leaf=5) for d in (3, 6, None)],
    "MLP": [dict(hidden_layer_sizes=(32,), alpha=a, learning_rate_init=1e-3) for a in (1e-3, 1e-1)],
}


def make_model(name, params, fast=False):
    """fast=True 只用在內層調參：SVC 不算機率，省時間。"""
    if name == "SVM":
        clf = SVC(kernel="rbf", probability=not fast, random_state=SEED, **params)
    elif name == "LR":
        clf = LogisticRegression(max_iter=1000, **params)
    elif name == "LDA":
        clf = LinearDiscriminantAnalysis(solver="lsqr", **params)
    elif name == "RF":
        clf = RandomForestClassifier(random_state=SEED, n_jobs=1, **params)
    elif name == "MLP":
        clf = MLPClassifier(max_iter=150, early_stopping=True, random_state=SEED, **params)
    else:
        raise ValueError(name)
    return make_pipeline(StandardScaler(), clf)


def p_focus(model, X):
    return model.predict_proba(X)[:, 1]


# ---------------------------------------------------------------- data
def load_dataset(path, window_seconds=WINDOW_SECONDS, overlap=OVERLAP_RATIO, mode=core.DEFAULT_MODE,
                 nperseg=core.NPERSEG):
    X, y, groups, rounds = [], [], [], []
    folders = sorted(f.path for f in os.scandir(path) if f.is_dir())
    if len(folders) < 3:
        raise SystemExit(f"在 {path} 找不到足夠的受試者資料夾 (需要至少 3 個)")
    for folder in folders:
        sid = os.path.basename(folder)
        n_by_class = [0, 0]
        for f in sorted(glob.glob(os.path.join(folder, "*.txt"))):
            m = re.match(r"^(.+)_(\d)_(\d+)\.txt$", os.path.basename(f))
            if not m or int(m.group(2)) not in (1, 2):
                continue                       # 只用 Relax(_1_) 和 Focus(_2_)
            label = int(m.group(2)) - 1
            feats = core.recording_to_features(np.loadtxt(f), window_seconds, overlap, mode, nperseg)
            X.append(feats)
            y.append(np.full(len(feats), label))
            groups.append(np.full(len(feats), sid))
            rounds.append(np.full(len(feats), int(m.group(3))))
            n_by_class[label] += len(feats)
        print(f"  {sid}: {n_by_class[0]} Relax 窗, {n_by_class[1]} Focus 窗")
    return (np.vstack(X), np.concatenate(y), np.concatenate(groups), np.concatenate(rounds))


# ---------------------------------------------------------------- tuning / evaluation
def tune(name, X, y, g, quick, n_splits=5):
    grid = GRIDS[name][:1] if quick else GRIDS[name]
    if len(grid) == 1:
        return grid[0]
    n_splits = min(n_splits, len(np.unique(g)))
    best_score, best = -1.0, grid[0]
    for params in grid:
        accs = []
        for tr, te in GroupKFold(n_splits).split(X, y, g):
            m = make_model(name, params, fast=True).fit(X[tr], y[tr])
            accs.append((m.predict(X[te]) == y[te]).mean())
        if np.mean(accs) > best_score + 1e-9:
            best_score, best = float(np.mean(accs)), params
    return best


def nested_loso(name, X, y, g, quick):
    """回傳 (每個窗的外層預測機率, 每位受試者選到的參數)。"""
    probs = np.zeros(len(y))
    chosen = {}
    for s in np.unique(g):
        te = g == s
        params = tune(name, X[~te], y[~te], g[~te], quick)
        probs[te] = p_focus(make_model(name, params).fit(X[~te], y[~te]), X[te])
        chosen[s] = params
    return probs, chosen


def subject_accuracies(probs, y, g, mask=None):
    mask = np.ones(len(y), bool) if mask is None else mask
    subs = np.unique(g)
    return np.array([((probs[mask & (g == s)] > 0.5).astype(int) == y[mask & (g == s)]).mean() for s in subs])


def personal_blend_eval(pop_probs, X, y, g, rounds, k):
    """使用者前 k 輪 (每類) 當校正資料；測試只算第 k+1 輪之後，並與純群體模型比較。"""
    res_pop, res_blend, res_personal = [], [], []
    for s in np.unique(g):
        cal = (g == s) & (rounds <= k)
        te = (g == s) & (rounds > k)
        personal = make_pipeline(StandardScaler(), LogisticRegression(C=PERSONAL_C, max_iter=1000)).fit(X[cal], y[cal])
        pp = p_focus(personal, X[te])
        blend = BLEND_POP_WEIGHT * pop_probs[te] + (1 - BLEND_POP_WEIGHT) * pp
        acc = lambda p: ((p > 0.5).astype(int) == y[te]).mean()
        res_pop.append(acc(pop_probs[te])); res_personal.append(acc(pp)); res_blend.append(acc(blend))
    return np.array(res_pop), np.array(res_personal), np.array(res_blend)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default="bci_dataset_115-1")
    ap.add_argument("--out", default="focus_relax_model.joblib")
    ap.add_argument("--summary", default="results_focus_relax.txt")
    ap.add_argument("--models", default="SVM,LR,LDA,RF,MLP")
    ap.add_argument("--feature-mode", choices=["logmean", "meanpsd"], default=core.DEFAULT_MODE,
                    help="logmean(預設): 兩個方向反應較對稱；meanpsd: 舊版")
    ap.add_argument("--window-seconds", type=float, default=WINDOW_SECONDS,
                    help="窗長 (秒)。5=較準；3=延遲少約 2 秒，準確率約低 1 個百分點")
    ap.add_argument("--overlap", type=float, default=OVERLAP_RATIO, help="窗重疊比例 (5 秒用 0.6；3 秒建議 0.67)")
    ap.add_argument("--nperseg", type=int, default=core.NPERSEG, help="Welch 子窗取樣點數 (5 秒窗 1024；3 秒窗 512)")
    ap.add_argument("--quick", action="store_true", help="不調參，只用每個模型的預設參數")
    args = ap.parse_args()

    t0 = time.time()
    print("載入資料 ...")
    X, y, g, rounds = load_dataset(args.dataset, args.window_seconds, args.overlap, args.feature_mode, args.nperseg)
    subs = np.unique(g)
    print(f"共 {len(subs)} 位受試者, {len(y)} 個窗 (Relax {np.sum(y == 0)}, Focus {np.sum(y == 1)})\n")

    lines = []
    out = lambda s="": (print(s), lines.append(s))
    out(f"Focus vs Relax, {len(subs)} subjects, window {args.window_seconds}s / overlap {args.overlap} / nperseg {args.nperseg}, "
        f"feature mode: {args.feature_mode}; features: {', '.join(core.feature_names(args.feature_mode))}")
    out("巢狀 LOSO (逐窗判斷，不含 B-1)" if not args.quick else "LOSO (--quick: 未調參)")
    out("=" * 70)

    results = {}
    for name in [m.strip() for m in args.models.split(",")]:
        probs, chosen = nested_loso(name, X, y, g, args.quick)
        accs = subject_accuracies(probs, y, g)
        results[name] = dict(probs=probs, accs=accs, chosen=chosen)
        out(f"{name:4s}  mean {accs.mean():.3f} +/- {accs.std():.3f}   "
            f"median {np.median(accs):.3f}   subjects >=75%: {(accs >= 0.75).sum()}/{len(subs)}   "
            f"[{time.time() - t0:.0f}s]")
    best = max(results, key=lambda n: results[n]["accs"].mean())
    out(f"\n最佳群體模型: {best} ({results[best]['accs'].mean():.3f})")

    out("\n各受試者準確率 (外層測試):")
    out("subject " + " ".join(f"{n:>6s}" for n in results))
    for i, s in enumerate(subs):
        out(f"{s:7s} " + " ".join(f"{results[n]['accs'][i]:6.3f}" for n in results))

    # confusion matrix of the best model (pooled)
    pred = (results[best]["probs"] > 0.5).astype(int)
    cm = np.array([[np.sum((y == i) & (pred == j)) for j in (0, 1)] for i in (0, 1)])
    out(f"\n{best} 合併混淆矩陣 (列=真實, 欄=預測):")
    out("            Relax   Focus")
    out(f"Relax    {cm[0, 0]:7d} {cm[0, 1]:7d}   recall {cm[0, 0] / cm[0].sum():.3f}")
    out(f"Focus    {cm[1, 0]:7d} {cm[1, 1]:7d}   recall {cm[1, 1] / cm[1].sum():.3f}")

    out("\n個人校正評估 (使用者先錄前 k 輪 Relax+Focus；測試為其後的輪次):")
    out("   k   純群體   純個人   混合(各50%)   混合>=75%的人數")
    calib = {}
    for k in (1, 2, 3):
        a, b, c = personal_blend_eval(results[best]["probs"], X, y, g, rounds, k)
        calib[k] = float(c.mean())
        out(f"   {k}   {a.mean():.3f}    {b.mean():.3f}    {c.mean():.3f}        {(c >= 0.75).sum()}/{len(subs)}")
    out("(每輪約 20 秒；k=2 代表每個狀態校正約 40 秒。混合權重與 C 是看過這 21 人的結果後定的，略偏樂觀。)")

    # final model on all subjects
    final_params = tune(best, X, y, g, args.quick, n_splits=7)
    final = make_model(best, final_params).fit(X, y)
    bundle = dict(
        pipeline=final, model_name=best, params=final_params,
        window_seconds=args.window_seconds, overlap_ratio=args.overlap, nperseg=args.nperseg, fs=core.FS,
        feature_names=core.feature_names(args.feature_mode), feature_mode=args.feature_mode,
        class_names=core.CLASS_NAMES,
        personal_C=PERSONAL_C, blend_pop_weight=BLEND_POP_WEIGHT,
        loso_mean=float(results[best]["accs"].mean()), loso_std=float(results[best]["accs"].std()),
        n_subjects=int(len(subs)),
    )
    model_path, summary_path = in_this_folder(args.out), in_this_folder(args.summary)
    joblib.dump(bundle, model_path)
    out(f"\n最終模型: {best} {final_params}  (用全部 {len(subs)} 人訓練) -> {model_path.name}")
    with open(summary_path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"模型已存到 {model_path}\n摘要已存到 {summary_path}  (共 {time.time() - t0:.0f} 秒)")


if __name__ == "__main__":
    main()
