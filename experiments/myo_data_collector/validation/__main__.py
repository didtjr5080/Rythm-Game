import argparse
import json
from . import validate_dataset

parser = argparse.ArgumentParser(description="MyoSync trial integrity check")
parser.add_argument("dataset")
args = parser.parse_args()
report = validate_dataset(args.dataset)
print(json.dumps(report, indent=2, ensure_ascii=False))
raise SystemExit(bool(report["findings"]))
