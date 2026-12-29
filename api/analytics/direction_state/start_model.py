"""A model to start from: price only, one input per lane. Nothing installs it. The editor puts it in the draft, and the
owner looks, changes what he wants, and saves (D-34: no invented default model). The numbers were fixed before any result."""
from __future__ import annotations

import json
from pathlib import Path

from api.models.direction import DirectionConfig, FastSettings, StrictModel


class StartModel(StrictModel):
    config: DirectionConfig
    fast: FastSettings
    reasons: dict[str, str]


START_MODEL = StartModel.model_validate(json.loads(Path(__file__).with_name('start_model.json').read_text(encoding='utf-8')))
