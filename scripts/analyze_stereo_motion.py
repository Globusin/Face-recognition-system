"""Офлайн-измерения и отчёт по записанным стереоэкспериментам."""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from utils.stereo.motion_experiment import experiment_path
from utils.stereo.motion_measurement import measure_experiment, read_json
from utils.stereo.motion_analysis import summarize, export


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('name')
    parser.add_argument('--samples',type=int,default=5,help='Измерений на попытку')
    parser.add_argument('--summary-only',action='store_true',help='Не повторять измерения')
    args=parser.parse_args()
    if args.samples<1:
        parser.error('Число измерений должно быть положительным')
    os.umask(0o077)
    folder=experiment_path(args.name)
    metadata=read_json(folder/'metadata.json')
    path=folder/'measurements.jsonl' if args.summary_only else measure_experiment(folder,args.samples)
    rows=[json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
    result=summarize(rows,metadata['limits']['max_vertical_px'])
    export(folder,result)
    for group in result['groups']:
        print(f"{group['group']}: попыток={group['trials']}, "
              f"UNKNOWN={group['mean_unknown_fraction']:.1%}, "
              f"геометрия={group['geometry_samples']}/{group['samples']}")
    print(f'Отчёт: {folder}/summary.json; графики: {folder}/plots')


if __name__=='__main__':
    main()
