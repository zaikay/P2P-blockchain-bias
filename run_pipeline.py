"""Headless CLI wrapper for the BiasChain Ausgrid data pipeline."""

import sys
from biaschain.data.pipeline import execute_pipeline, main, parse_args, stage_outputs

__all__ = ["execute_pipeline", "main", "parse_args", "stage_outputs"]

if __name__ == "__main__":
    sys.exit(main())
