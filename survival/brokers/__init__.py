"""Brokers execute orders. Every broker implements the same `submit` call, so any wallet can plug in."""

from survival.brokers.base import Broker
from survival.brokers.manual import ManualBroker
from survival.brokers.paper import PaperBroker

__all__ = ["Broker", "ManualBroker", "PaperBroker"]
