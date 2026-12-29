"""What exactly was calculated: the rules, the fast lane and the version of the state map, under one short id."""
from __future__ import annotations

from typing import Literal

from pydantic import model_validator

from api.analytics import direction
from api.analytics.direction_state.state import LongRule
from api.models.direction import DirectionConfig, FastSettings, StrictModel


class DirectionProfile(StrictModel):
    schema_version: Literal[1] = 1
    config: DirectionConfig
    config_version: str
    fast: FastSettings | None = None
    long_rule: LongRule = 'both'
    state_map: Literal['v2'] = 'v2'

    @model_validator(mode='after')
    def same_rules(self):
        if direction.store.digest(self.config.model_dump()) != self.config_version:
            raise ValueError('The version does not belong to these rules')
        return self

    @property
    def profile_id(self) -> str:
        return direction.store.digest(self.model_dump())[:12]
