"""Train a bounded text-only MedGemma QLoRA pilot on a local CPU."""

import argparse
import json
import math
from pathlib import Path
import random
import re
import time

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoTokenizer, BitsAndBytesConfig, Gemma3Config, Gemma3ForCausalLM
from transformers.utils import logging


def read_examples(path, seed):
    with path.open(encoding="utf-8") as stream:
        examples = [json.loads(line) for line in stream]
    random.Random(seed).shuffle(examples)
    return examples


def encode_example(tokenizer, example, max_tokens):
    messages = example["prompt"]
    prefix = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    complete = tokenizer.apply_chat_template(
        messages + example["completion"], tokenize=False, add_generation_prompt=False
    )
    if not complete.startswith(prefix):
        raise ValueError("The checkpoint chat template did not preserve the prompt prefix")
    prompt_ids = tokenizer.encode(prefix, add_special_tokens=False)
    answer_ids = tokenizer.encode(complete[len(prefix):], add_special_tokens=False)
    if not (prompt_ids and answer_ids):
        raise ValueError("The prompt and completion must both contain tokens")
    if len(prompt_ids) + len(answer_ids) > max_tokens:
        return None
    return torch.tensor([prompt_ids + answer_ids]), torch.tensor(answer_ids)


def loss_for(model, batch):
    inputs, answers = batch
    output = model(input_ids=inputs, use_cache=False, logits_to_keep=len(answers) + 1)
    return torch.nn.functional.cross_entropy(output.logits[0, :-1].float(), answers)


def save_adapter(model, directory):
    temporary = directory.with_name(directory.name + ".incoming")
    temporary.mkdir(mode=0o700)
    model.save_pretrained(temporary, safe_serialization=True, save_embedding_layers=False)
    temporary.rename(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--steps", type=int, default=16)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--max-tokens", type=int, default=512)
    args = parser.parse_args()
    if min(args.steps, args.threads, args.max_tokens) < 1:
        parser.error("Steps, threads, and token limit must be positive")
    args.output.mkdir(mode=0o700)
    torch.manual_seed(42)
    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    logging.set_verbosity_error()
    tokenizer = AutoTokenizer.from_pretrained(args.checkpoint, local_files_only=True)
    training = read_examples(args.data / "train.jsonl", 42)
    validation = read_examples(args.data / "validation.jsonl", 42)
    training_batches = [batch for row in training if (batch := encode_example(tokenizer, row, args.max_tokens)) is not None]
    validation_batches = [batch for row in validation if (batch := encode_example(tokenizer, row, args.max_tokens)) is not None]
    if len(training_batches) < args.steps or not validation_batches:
        raise ValueError("Insufficient examples under the token limit")
    config = Gemma3Config.from_pretrained(args.checkpoint, local_files_only=True)
    quantization = BitsAndBytesConfig(
        load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True,
    )
    print(f"Loading MedGemma text weights on CPU. {len(training_batches)} training examples fit the token limit.", flush=True)
    model, loading = Gemma3ForCausalLM.from_pretrained(
        args.checkpoint, config=config.text_config, dtype=torch.bfloat16,
        local_files_only=True, device_map={"": "cpu"}, quantization_config=quantization,
        attn_implementation="eager",
        output_loading_info=True,
    )
    unexpected_text = [k for k in loading["unexpected_keys"] if not k.startswith(("vision_tower.", "multi_modal_projector."))]
    missing = set(loading["missing_keys"]) - {"lm_head.weight"}
    if missing or unexpected_text or loading["mismatched_keys"]:
        raise RuntimeError(f"Text weights did not load exactly: missing={sorted(missing)[:8]}, unexpected={unexpected_text[:8]}")
    targets = [name for name, _ in model.named_modules() if re.fullmatch(r"model\.layers\.\d+\.self_attn\.(q_proj|v_proj)", name)]
    if len(targets) != 2 * config.text_config.num_hidden_layers:
        raise RuntimeError("Did not find the expected text-attention projection layers")
    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model = get_peft_model(model, LoraConfig(
        task_type="CAUSAL_LM", r=4, lora_alpha=8, target_modules=targets, lora_dropout=0.0, bias="none"
    ))
    model.train()
    trainable = [parameter for parameter in model.parameters() if parameter.requires_grad]
    optimizer = torch.optim.AdamW(trainable, lr=5e-5)
    print(f"Starting {args.steps} optimizer steps on {sum(p.numel() for p in trainable):,} LoRA parameters.", flush=True)
    for step, batch in enumerate(training_batches[:args.steps], start=1):
        start = time.monotonic()
        optimizer.zero_grad(set_to_none=True)
        loss = loss_for(model, batch)
        loss_value = loss.detach().item()
        if not math.isfinite(loss_value):
            raise RuntimeError("Encountered a non-finite training loss")
        loss.backward()
        norm = torch.nn.utils.clip_grad_norm_(trainable, 1.0, error_if_nonfinite=True).item()
        if norm == 0:
            raise RuntimeError("No gradient reached the adapter")
        optimizer.step()
        metrics = {"step": step, "loss": loss_value, "gradient_norm": norm, "seconds": round(time.monotonic() - start, 2)}
        with (args.output / "metrics.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(metrics) + "\n")
        if step in (1, args.steps):
            save_adapter(model, args.output / f"adapter-step-{step}")
        print(json.dumps(metrics), flush=True)
    model.eval()
    with torch.no_grad():
        losses = [loss_for(model, batch).item() for batch in validation_batches[:4]]
    print(json.dumps({"validation_examples": len(losses), "mean_validation_loss": sum(losses) / len(losses)}), flush=True)


if __name__ == "__main__":
    main()
