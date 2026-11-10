import argparse
from pathlib import Path


def parse_args():
    parser = argparse.ArgumentParser(
        description="Train a one-class YOLO pill detector."
    )
    parser.add_argument("--data", type=Path, required=True, help="Dataset YAML")
    parser.add_argument("--model", default="yolo11n.pt", help="Base YOLO weights")
    parser.add_argument("--epochs", type=int, default=100)
    parser.add_argument("--imgsz", type=int, default=640)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--device", help="Training device, for example 0 or cpu")
    parser.add_argument("--freeze", type=int, help="Freeze the first N model layers")
    parser.add_argument("--patience", type=int, default=20, help="Early stopping patience")
    parser.add_argument("--cpu-threads", type=int, help="Limit CPU training threads")
    parser.add_argument("--optimizer", help="Training optimizer, for example AdamW")
    parser.add_argument("--lr0", type=float, help="Initial learning rate")
    parser.add_argument("--mosaic", type=float, help="Mosaic augmentation probability")
    parser.add_argument("--warmup-epochs", type=float, help="Optimizer warmup epochs")
    parser.add_argument("--project", default="runs/detect")
    parser.add_argument("--name", default="pill_detector")
    args = parser.parse_args()

    if not args.data.is_file():
        parser.error(f"dataset YAML not found: {args.data}")
    if args.cpu_threads is not None and args.cpu_threads < 1:
        parser.error("--cpu-threads must be positive")

    return args


def main():
    args = parse_args()

    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise SystemExit(
            "Ultralytics is required. Install it with: pip install ultralytics"
        ) from exc

    model = YOLO(args.model)
    if args.cpu_threads is not None:
        import torch
        torch.set_num_threads(args.cpu_threads)
        # CPU device selection resets PyTorch threads; apply the limit afterward.
        model.add_callback("on_train_start", lambda trainer: torch.set_num_threads(args.cpu_threads))
    train_options = {
        "data": str(args.data.resolve()),
        "epochs": args.epochs,
        "imgsz": args.imgsz,
        "batch": args.batch,
        "workers": args.workers,
        "project": str(Path(args.project).resolve()),
        "name": args.name,
        "patience": args.patience,
    }
    if args.device:
        train_options["device"] = args.device
    if args.freeze is not None:
        train_options["freeze"] = args.freeze
    for name in ("optimizer", "lr0", "mosaic", "warmup_epochs"):
        value = getattr(args, name)
        if value is not None:
            train_options[name] = value

    model.train(**train_options)

    best_weights = Path(model.trainer.save_dir) / "weights" / "best.pt"
    if not best_weights.is_file():
        raise RuntimeError(f"Training finished without expected weights: {best_weights}")

    print(f"Best weights: {best_weights.resolve()}")


if __name__ == "__main__":
    main()
