"""CT-5 synthetic forward-pass test with random tiny-network weights.

This validates tensor shape/finiteness through the SegResNet architecture.
Random weights cannot validate segmentation quality or clinical behaviour.
"""

import torch
from monai.networks.nets import SegResNet


def test_ct5_synthetic_forward():
    torch.manual_seed(11)
    network = SegResNet(
        spatial_dims=3,
        in_channels=1,
        out_channels=105,
        init_filters=8,
        blocks_down=(1, 2, 2, 4),
        blocks_up=(1, 1, 1),
        dropout_prob=0.0,
    )
    network.eval()

    input_tensor = torch.linspace(-1.0, 1.0, 32**3).reshape(1, 1, 32, 32, 32)
    with torch.no_grad():
        output = network(input_tensor)

    assert output.shape == (1, 105, 32, 32, 32)
    assert output.dtype == torch.float32
    assert torch.isfinite(output).all()
    assert output.abs().sum() > 0
