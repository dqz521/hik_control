#!/bin/bash
# SBS 微调超参扫描（事件级同衣判别）：串行训练 + 评估
set -u
PY=/opt/hik_control/backend/.venv/bin/python3
TRAIN=/opt/hik_control/training/train_sbs_finetune.py
EVAL=/opt/hik_control/training/eval_reid.py
LOG=/opt/hik_control/finetune_data/sbs_runs/sweep.log
mkdir -p /opt/hik_control/finetune_data/sbs_runs

run() {
    local name=$1; shift
    echo "===== $(date +%H:%M:%S) TRAIN $name : $* =====" >> $LOG
    $PY $TRAIN --run-name "$name" --batch-p 4 "$@" >> $LOG 2>&1
    echo "===== $(date +%H:%M:%S) EVAL  $name =====" >> $LOG
    $PY $EVAL --ckpt /opt/hik_control/finetune_data/sbs_runs/$name/model_final.pth --tag "$name" >> $LOG 2>&1
    echo "----- $name done -----" >> $LOG
}

EV="--class-mode event --cls-layer Linear --lr 1e-3"

run ev_bb1e5_e120  $EV --lr-backbone 1e-5 --epochs 120
run ev_bb5e5_e120  $EV --lr-backbone 5e-5 --epochs 120
run ev_bb1e4_e60   $EV --lr-backbone 1e-4 --epochs 60
run ev_frozen_e300 $EV --lr-backbone 0    --epochs 300 --freeze-backbone
run ev_notri_e120  $EV --lr-backbone 5e-5 --epochs 120 --no-triplet
run ps_bb5e5_e120  --class-mode person --cls-layer Linear --lr 1e-3 --lr-backbone 5e-5 --epochs 120

echo "===== ALL DONE $(date +%H:%M:%S) =====" >> $LOG
