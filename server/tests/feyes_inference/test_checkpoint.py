import pytest
from pathlib import Path
from feyes_inference.pcbvision_unet import load_checkpoint


def test_missing_checkpoint_fails_closed(tmp_path):
    with pytest.raises(FileNotFoundError): load_checkpoint(tmp_path/'missing.pth')
