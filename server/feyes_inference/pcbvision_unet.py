"""Pinned PCB-Vision RGB U-Net adapter. Checkpoints must be author-verified."""
from __future__ import annotations
import hashlib
from pathlib import Path

CLASS_MAP = {0: "others", 1: "ic", 2: "capacitor", 3: "connector"}
SOURCE_COMMIT = "f2926dd87d8c2c3e9724335e00716c1a47e6fafa"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_model():
    try:
        import torch.nn as nn
        import torchvision.transforms.functional as TF
    except Exception as exc:  # pragma: no cover - environment-specific
        raise RuntimeError("PyTorch/torchvision are required for PCB-Vision inference") from exc

    class DoubleConv(nn.Module):
        def __init__(self, in_channels: int, out_channels: int):
            super().__init__()
            self.conv = nn.Sequential(
                nn.Conv2d(in_channels, out_channels, 3, 1, 1, bias=False),
                nn.BatchNorm2d(out_channels), nn.ReLU(inplace=True),
                nn.Conv2d(out_channels, out_channels, 3, 1, 1, bias=False),
                nn.BatchNorm2d(out_channels), nn.ReLU(inplace=True),
            )
        def forward(self, x):
            return self.conv(x)

    class UNET(nn.Module):
        def __init__(self, in_channels=3, out_channels=4, features=(64,128,256,512)):
            super().__init__()
            self.ups, self.downs = nn.ModuleList(), nn.ModuleList()
            self.pool = nn.MaxPool2d(2, 2)
            for feature in features:
                self.downs.append(DoubleConv(in_channels, feature)); in_channels = feature
            for feature in reversed(features):
                self.ups.append(nn.ConvTranspose2d(feature*2, feature, 2, 2))
                self.ups.append(DoubleConv(feature*2, feature))
            self.bottleneck = DoubleConv(features[-1], features[-1]*2)
            self.final_conv = nn.Conv2d(features[0], out_channels, 1)
        def forward(self, x):
            skips=[]
            for down in self.downs:
                x=down(x); skips.append(x); x=self.pool(x)
            x=self.bottleneck(x); skips=skips[::-1]
            for idx in range(0,len(self.ups),2):
                x=self.ups[idx](x); skip=skips[idx//2]
                if x.shape != skip.shape: x=TF.resize(x,size=skip.shape[2:])
                x=self.ups[idx+1](__import__('torch').cat((skip,x),dim=1))
            return self.final_conv(x)
    return UNET(in_channels=3, out_channels=4)


def load_checkpoint(path: Path, device: str = "cpu"):
    import torch
    if not path.is_file():
        raise FileNotFoundError(f"Verified PCB-Vision checkpoint not found: {path}")
    model = build_model()
    payload = torch.load(path, map_location=device, weights_only=True)
    state = payload.get("state_dict", payload) if isinstance(payload, dict) else payload
    if not isinstance(state, dict):
        raise ValueError("Checkpoint does not contain a state_dict")
    # Deliberately strict: no key rewriting, partial loads, or random-weight fallback.
    model.load_state_dict(state, strict=True)
    model.to(device).eval()
    return model, sha256_file(path)
