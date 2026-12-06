import json
import sys

import pytest

from app.ml import register_model


@pytest.mark.parametrize(
    "dataset_metadata",
    [None, {}, {"demonstration_only": True}],
)
def test_registration_rejects_demo_or_unclassified_training_manifests(tmp_path, monkeypatch, dataset_metadata):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"dataset_metadata": dataset_metadata}), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "register_model.py",
            "--organization-id",
            "00000000-0000-0000-0000-000000000001",
            "--manifest",
            str(manifest),
        ],
    )

    with pytest.raises(SystemExit, match="explicitly classified non-demonstration dataset"):
        register_model.main()
