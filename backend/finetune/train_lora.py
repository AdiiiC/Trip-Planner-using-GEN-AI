"""QLoRA supervised fine-tuning of a small open model on the distilled itinerary set.

    cd backend
    pip install -r finetune/requirements.txt
    python -m finetune.train_lora --data finetune/data --out finetune/runs/qwen2.5-1.5b

Loss is computed on the assistant completion only, so the model is not trained
to reproduce the prompt. Defaults fit a single 16 GB GPU (Colab T4 / L4).
"""

from __future__ import annotations

import argparse
import json
import pathlib


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-model", default="Qwen/Qwen2.5-1.5B-Instruct")
    p.add_argument("--data", type=pathlib.Path, default=pathlib.Path("finetune/data"))
    p.add_argument("--out", type=pathlib.Path, default=pathlib.Path("finetune/runs/qwen2.5-1.5b"))
    p.add_argument("--epochs", type=float, default=2)
    p.add_argument("--lr", type=float, default=2e-4)
    p.add_argument("--batch-size", type=int, default=2)
    p.add_argument("--grad-accum", type=int, default=8)
    p.add_argument("--max-length", type=int, default=4096)
    p.add_argument("--lora-r", type=int, default=16)
    p.add_argument("--lora-alpha", type=int, default=32)
    p.add_argument("--lora-dropout", type=float, default=0.05)
    p.add_argument(
        "--four-bit",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="QLoRA (needs CUDA + bitsandbytes); --no-four-bit for plain LoRA",
    )
    p.add_argument("--merge", action="store_true", help="also save base+adapter merged weights")
    p.add_argument("--seed", type=int, default=42)
    return p.parse_args()


def main() -> None:
    args = parse_args()

    import torch
    from datasets import load_dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from trl import SFTConfig, SFTTrainer

    cuda = torch.cuda.is_available()
    bf16 = cuda and torch.cuda.is_bf16_supported()
    dtype = torch.bfloat16 if bf16 else torch.float16 if cuda else torch.float32

    data = load_dataset(
        "json",
        data_files={
            "train": str(args.data / "train.jsonl"),
            "validation": str(args.data / "val.jsonl"),
        },
    )
    # Conversational prompt/completion format: TRL applies the chat template and masks the prompt.
    data = data.select_columns(["prompt", "completion"])

    quant = None
    if args.four_bit:
        quant = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=dtype,
        )
    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    model = AutoModelForCausalLM.from_pretrained(
        args.base_model,
        quantization_config=quant,
        torch_dtype=dtype,
        device_map="auto",
    )

    peft_config = LoraConfig(
        r=args.lora_r,
        lora_alpha=args.lora_alpha,
        lora_dropout=args.lora_dropout,
        target_modules="all-linear",
        task_type="CAUSAL_LM",
    )
    config = SFTConfig(
        output_dir=str(args.out / "checkpoints"),
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        per_device_eval_batch_size=args.batch_size,
        gradient_accumulation_steps=args.grad_accum,
        learning_rate=args.lr,
        lr_scheduler_type="cosine",
        warmup_ratio=0.03,
        max_length=args.max_length,
        completion_only_loss=True,
        gradient_checkpointing=True,
        bf16=bf16,
        fp16=cuda and not bf16,
        eval_strategy="steps",
        eval_steps=25,
        save_strategy="steps",
        save_steps=25,
        save_total_limit=2,
        load_best_model_at_end=True,
        metric_for_best_model="eval_loss",
        logging_steps=5,
        report_to="none",
        seed=args.seed,
    )
    trainer = SFTTrainer(
        model=model,
        args=config,
        train_dataset=data["train"],
        eval_dataset=data["validation"],
        processing_class=tokenizer,
        peft_config=peft_config,
    )
    trainer.train()

    adapter_dir = args.out / "adapter"
    trainer.save_model(str(adapter_dir))
    tokenizer.save_pretrained(str(adapter_dir))
    metrics = trainer.evaluate()

    if args.merge:
        from peft import PeftModel

        # Merge into full-precision weights; merging into a 4-bit base loses accuracy.
        base = AutoModelForCausalLM.from_pretrained(args.base_model, torch_dtype=dtype)
        merged = PeftModel.from_pretrained(base, str(adapter_dir)).merge_and_unload()
        merged.save_pretrained(str(args.out / "merged"))
        tokenizer.save_pretrained(str(args.out / "merged"))

    summary = {
        "base_model": args.base_model,
        "train_examples": len(data["train"]),
        "val_examples": len(data["validation"]),
        "hyperparameters": {k: str(v) if isinstance(v, pathlib.Path) else v for k, v in vars(args).items()},
        "final_eval": metrics,
        "log_history": trainer.state.log_history,
    }
    (args.out / "train_summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps({"adapter": str(adapter_dir), "eval_loss": metrics.get("eval_loss")}, indent=2))


if __name__ == "__main__":
    main()
