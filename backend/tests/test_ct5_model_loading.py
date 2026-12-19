"""CT-5 checkpoint-loading tests.

CI uses a tiny randomly initialized SegResNet state dict to verify strict
save/load behaviour without private weights. That proves serialization and
architecture-key compatibility for the tiny configuration only, not trained
whole-body segmentation accuracy. The genuine checkpoint test is labelled
and skipped until model.pt is supplied.
"""

from pathlib import Path

import pytest
import torch
from monai.networks.nets import SegResNet


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BUNDLE_DIR = PROJECT_ROOT / "models" / "monai" / "wholeBody_ct_segmentation"
MODEL_PATH = BUNDLE_DIR / "models" / "model.pt"


def build_ct5_network(*, tiny: bool = True):
    return SegResNet(
        spatial_dims=3,
        in_channels=1,
        out_channels=105,
        init_filters=8 if tiny else 32,
        blocks_down=(1, 2, 2, 4),
        blocks_up=(1, 1, 1),
        dropout_prob=0.0 if tiny else 0.2,
    )


def test_ct5_bundle_and_synthetic_checkpoint_exist(tmp_path):
    assert BUNDLE_DIR.exists()
    assert (BUNDLE_DIR / "configs" / "inference.json").exists()

    checkpoint_path = tmp_path / "synthetic-model.pt"
    torch.save(build_ct5_network().state_dict(), checkpoint_path)
    assert checkpoint_path.exists()
    assert checkpoint_path.stat().st_size > 0


def test_ct5_synthetic_checkpoint_loads_strictly(tmp_path):
    torch.manual_seed(7)
    source = build_ct5_network()
    checkpoint_path = tmp_path / "synthetic-model.pt"
    torch.save({"model": source.state_dict()}, checkpoint_path)

    checkpoint = torch.load(
        checkpoint_path, map_location="cpu", weights_only=True
    )
    state_dict = checkpoint["model"]
    target = build_ct5_network()
    missing, unexpected = target.load_state_dict(state_dict, strict=True)
    assert missing == []
    assert unexpected == []

    source_first = next(source.parameters()).detach()
    target_first = next(target.parameters()).detach()
    assert torch.equal(source_first, target_first)
    target.eval()
    assert not target.training


@pytest.mark.skipif(
    not MODEL_PATH.exists(),
    reason="genuine CT-5 checkpoint test requires private whole-body model.pt",
)
def test_real_ct5_checkpoint_loads_when_supplied():
    network = build_ct5_network(tiny=False)
    checkpoint = torch.load(MODEL_PATH, map_location="cpu", weights_only=False)
    state_dict = checkpoint["model"] if isinstance(checkpoint, dict) and "model" in checkpoint else checkpoint
    missing, unexpected = network.load_state_dict(state_dict, strict=True)
    assert missing == []
    assert unexpected == []
