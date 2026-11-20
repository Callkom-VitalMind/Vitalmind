#!/usr/bin/env python3
"""
VitalMind Audio Model Training Script
======================================
Fine-tunes Whisper-small on a medical/clinical speech dataset (Common Voice EN)
optimised for Jetson Orin (ARM64, CUDA optional).

Usage on Jetson:
  cd /mnt/ssd/vitalmind
  .venv/bin/python -B Code/vitalmind_pc_receiver/train_whisper.py

Requirements (installed by setup_audio_training.sh):
  transformers>=4.39, datasets>=2.18, evaluate, jiwer, accelerate, soundfile, librosa
"""

import argparse
import os
import sys
import json
import time
import logging
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("vitalmind.train")

# ---------------------------------------------------------------------------
# Config defaults
# ---------------------------------------------------------------------------
DEFAULT_MODEL    = "openai/whisper-small"       # ~242 MB – good accuracy/speed for Jetson
DEFAULT_DATASET  = "mozilla-foundation/common_voice_17_0"
DEFAULT_LANGUAGE = "en"
DEFAULT_EPOCHS   = 3
DEFAULT_BATCH    = 4                            # safe for 8 GB Jetson RAM
DEFAULT_LR       = 1e-5
DEFAULT_OUT      = "/mnt/ssd/vitalmind/models/whisper-vitalmind"
DEFAULT_DATA_DIR = "/mnt/ssd/vitalmind/training_data"


def parse_args():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model",       default=DEFAULT_MODEL)
    p.add_argument("--dataset",     default=DEFAULT_DATASET)
    p.add_argument("--language",    default=DEFAULT_LANGUAGE)
    p.add_argument("--epochs",      type=int,   default=DEFAULT_EPOCHS)
    p.add_argument("--batch",       type=int,   default=DEFAULT_BATCH)
    p.add_argument("--lr",          type=float, default=DEFAULT_LR)
    p.add_argument("--output-dir",  default=DEFAULT_OUT)
    p.add_argument("--data-dir",    default=DEFAULT_DATA_DIR)
    p.add_argument("--max-train",   type=int,   default=10000, help="Max training samples (None=all)")
    p.add_argument("--max-eval",    type=int,   default=500,   help="Max eval samples")
    p.add_argument("--resume",      action="store_true", help="Resume from last checkpoint")
    p.add_argument("--fp16",        action="store_true", default=False, help="Use fp16 (enable if GPU available)")
    p.add_argument("--dry-run",     action="store_true", help="Just test imports and dataset loading")
    return p.parse_args()


def check_imports():
    missing = []
    for pkg in ["transformers", "datasets", "evaluate", "jiwer", "accelerate", "soundfile", "librosa", "torch"]:
        try:
            __import__(pkg)
        except ImportError:
            missing.append(pkg)
    if missing:
        log.error("Missing packages: %s — run setup_audio_training.sh first", missing)
        sys.exit(1)
    log.info("All imports OK")


def load_dataset_splits(args):
    from datasets import load_dataset, Audio
    log.info("Loading dataset: %s language=%s", args.dataset, args.language)
    cache = os.path.join(args.data_dir, "hf_cache")
    os.makedirs(cache, exist_ok=True)

    # Common Voice requires accepting terms; use trust_remote_code=True
    train_ds = load_dataset(
        args.dataset, args.language,
        split=f"train[:{args.max_train}]" if args.max_train else "train",
        cache_dir=cache,
        trust_remote_code=True,
    )
    eval_ds = load_dataset(
        args.dataset, args.language,
        split=f"validation[:{args.max_eval}]" if args.max_eval else "validation",
        cache_dir=cache,
        trust_remote_code=True,
    )
    # Resample to 16 kHz (Whisper standard)
    train_ds = train_ds.cast_column("audio", Audio(sampling_rate=16_000))
    eval_ds  = eval_ds.cast_column("audio", Audio(sampling_rate=16_000))
    log.info("Train: %d examples  |  Eval: %d examples", len(train_ds), len(eval_ds))
    return train_ds, eval_ds


def build_preprocessor(args):
    from transformers import WhisperFeatureExtractor, WhisperTokenizer, WhisperProcessor
    feature_extractor = WhisperFeatureExtractor.from_pretrained(args.model)
    tokenizer = WhisperTokenizer.from_pretrained(
        args.model, language=args.language, task="transcribe"
    )
    processor = WhisperProcessor.from_pretrained(
        args.model, language=args.language, task="transcribe"
    )
    return processor, feature_extractor, tokenizer


def make_prepare_fn(processor):
    def prepare(batch):
        # Load audio
        audio = batch["audio"]
        # Compute log-Mel spectrogram
        batch["input_features"] = processor.feature_extractor(
            audio["array"], sampling_rate=audio["sampling_rate"]
        ).input_features[0]
        # Tokenise sentence
        batch["labels"] = processor.tokenizer(batch["sentence"]).input_ids
        return batch
    return prepare


def compute_metrics_fn(tokenizer):
    import evaluate
    metric = evaluate.load("wer")
    def compute_metrics(pred):
        import numpy as np
        pred_ids    = pred.predictions
        label_ids   = pred.label_ids
        label_ids[label_ids == -100] = tokenizer.pad_token_id
        pred_str  = tokenizer.batch_decode(pred_ids,  skip_special_tokens=True)
        label_str = tokenizer.batch_decode(label_ids, skip_special_tokens=True)
        wer = metric.compute(predictions=pred_str, references=label_str)
        log.info("WER: %.4f", wer)
        return {"wer": wer}
    return compute_metrics


def train(args):
    import torch
    from transformers import (
        WhisperForConditionalGeneration,
        Seq2SeqTrainer,
        Seq2SeqTrainingArguments,
    )
    from dataclasses import dataclass
    from typing import Any, Dict, List, Union

    processor, feature_extractor, tokenizer = build_preprocessor(args)
    train_ds, eval_ds = load_dataset_splits(args)

    log.info("Preprocessing datasets …")
    train_ds = train_ds.map(make_prepare_fn(processor), remove_columns=train_ds.column_names, num_proc=2)
    eval_ds  = eval_ds.map(make_prepare_fn(processor),  remove_columns=eval_ds.column_names,  num_proc=2)

    model = WhisperForConditionalGeneration.from_pretrained(args.model)
    model.generation_config.language = args.language
    model.generation_config.task = "transcribe"
    model.generation_config.forced_decoder_ids = None

    @dataclass
    class DataCollatorSpeechSeq2SeqWithPadding:
        processor: Any
        decoder_start_token_id: int

        def __call__(self, features: List[Dict[str, Union[List[int], torch.Tensor]]]) -> Dict[str, torch.Tensor]:
            input_features = [{"input_features": f["input_features"]} for f in features]
            batch = self.processor.feature_extractor.pad(input_features, return_tensors="pt")
            label_features = [{"input_ids": f["labels"]} for f in features]
            labels_batch   = self.processor.tokenizer.pad(label_features, return_tensors="pt")
            labels = labels_batch["input_ids"].masked_fill(labels_batch.attention_mask.ne(1), -100)
            if (labels[:, 0] == self.decoder_start_token_id).all().cpu().item():
                labels = labels[:, 1:]
            batch["labels"] = labels
            return batch

    data_collator = DataCollatorSpeechSeq2SeqWithPadding(
        processor=processor,
        decoder_start_token_id=model.config.decoder_start_token_id,
    )

    use_cuda = torch.cuda.is_available()
    log.info("CUDA available: %s", use_cuda)

    training_args = Seq2SeqTrainingArguments(
        output_dir=args.output_dir,
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch,
        per_device_eval_batch_size=args.batch,
        gradient_accumulation_steps=2,
        learning_rate=args.lr,
        warmup_steps=100,
        max_steps=-1,
        gradient_checkpointing=True,
        fp16=args.fp16 and use_cuda,
        evaluation_strategy="epoch",
        save_strategy="epoch",
        logging_steps=25,
        predict_with_generate=True,
        generation_max_length=225,
        load_best_model_at_end=True,
        metric_for_best_model="wer",
        greater_is_better=False,
        push_to_hub=False,
        dataloader_num_workers=2,
        report_to="none",
    )

    trainer = Seq2SeqTrainer(
        args=training_args,
        model=model,
        train_dataset=train_ds,
        eval_dataset=eval_ds,
        data_collator=data_collator,
        compute_metrics=compute_metrics_fn(tokenizer),
        processing_class=processor.feature_extractor,
    )

    log.info("Starting training … output → %s", args.output_dir)
    t0 = time.time()
    if args.resume:
        trainer.train(resume_from_checkpoint=True)
    else:
        trainer.train()
    elapsed = time.time() - t0
    log.info("Training done in %.1f s (%.1f min)", elapsed, elapsed / 60)

    log.info("Saving model …")
    trainer.save_model(args.output_dir)
    processor.save_pretrained(args.output_dir)

    # Save a quick summary
    summary = {
        "base_model": args.model,
        "dataset": args.dataset,
        "language": args.language,
        "epochs": args.epochs,
        "train_samples": len(train_ds),
        "eval_samples": len(eval_ds),
        "output_dir": args.output_dir,
        "training_time_s": round(elapsed, 1),
        "cuda": use_cuda,
    }
    summary_path = os.path.join(args.output_dir, "training_summary.json")
    with open(summary_path, "w") as f:
        json.dump(summary, f, indent=2)
    log.info("Summary → %s", summary_path)
    log.info("Done! Model saved to %s", args.output_dir)


if __name__ == "__main__":
    args = parse_args()
    check_imports()

    if args.dry_run:
        log.info("Dry run: checking dataset access …")
        load_dataset_splits(args)
        log.info("Dry run OK — imports and dataset access working.")
        sys.exit(0)

    os.makedirs(args.output_dir, exist_ok=True)
    os.makedirs(args.data_dir, exist_ok=True)
    train(args)
