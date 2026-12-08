"""Entry point for the standalone monitoring agent process: python -m app.agent.runner"""
import signal

from app.agent.agent import MonitoringAgent
from app.core.logging import setup_logging


def main() -> None:
    setup_logging()
    agent = MonitoringAgent()
    signal.signal(signal.SIGTERM, lambda *_: agent.stop())
    signal.signal(signal.SIGINT, lambda *_: agent.stop())
    agent.run_forever()


if __name__ == "__main__":
    main()
