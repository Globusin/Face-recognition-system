"""Статистический анализ: единица сравнения — независимая попытка."""
import csv
import json
from collections import Counter, defaultdict
from html import escape

import numpy as np

from utils.stereo.two_view_pad import GROUP_NAMES, GROUP_LENGTHS

GROUP = {
    'static': 'static', 'slow_turn_left': 'slow_turn', 'slow_turn_right': 'slow_turn',
    'fast_turn_left': 'fast_turn', 'fast_turn_right': 'fast_turn',
    'approach': 'approach', 'retreat': 'retreat',
    'pitch_up': 'pitch', 'pitch_down': 'pitch',
}


def stats(values):
    if not values:
        return dict(n=0, mean=None, median=None, p95=None)
    return dict(n=len(values), mean=float(np.mean(values)),
                median=float(np.median(values)), p95=float(np.percentile(values,95)))


def errors(row):
    values = (row.get('diagnostics') or {}).get('vertical_errors_px')
    return values if isinstance(values,list) and len(values)==31 else None


def motion(row):
    values = [v['median_px_s'] for v in (row.get('motion') or {}).values()
              if v is not None]
    return max(values) if len(values)==2 else None


def summarize(rows, threshold):
    trials = defaultdict(list)
    for row in rows:
        trials[(row['trial'],row['condition'])].append(row)
    trial_rows = []
    by_group = defaultdict(list)
    for (number,condition), items in sorted(trials.items()):
        vectors = [errors(row) for row in items if errors(row) is not None]
        med = [float(np.median(v)) for v in vectors]
        maxima = [max(v) for v in vectors]
        counts = Counter(row['decision'] for row in items)
        speed = [motion(r) for r in items if motion(r) is not None]
        delta = [r['delta_ms'] for r in items if r.get('delta_ms') is not None]
        q = [motion(r)*r['delta_ms']/1000 for r in items
             if motion(r) is not None and r.get('delta_ms') is not None]
        matched = [(float(np.median(errors(r))), r['delta_ms'], motion(r))
                   for r in items if errors(r) is not None
                   and r.get('delta_ms') is not None and motion(r) is not None]
        item = dict(trial=number, condition=condition, group=GROUP.get(condition,condition),
                    samples=len(items), geometry_samples=len(vectors),
                    measured=sum(r.get('status')=='measured' for r in items),
                    live=counts['LIVE'], spoof=counts['SPOOF'], unknown=counts['UNKNOWN'],
                    unknown_fraction=counts['UNKNOWN']/len(items),
                    median_vertical_px=stats(med)['median'],
                    worst_vertical_px=stats(maxima)['p95'],
                    mean_delta_ms=stats(delta)['mean'], mean_speed_px_s=stats(speed)['mean'],
                    mean_motion_risk_px=stats(q)['mean'],
                    matched_vertical_px=stats([m[0] for m in matched])['mean'],
                    matched_delta_ms=stats([m[1] for m in matched])['mean'],
                    matched_speed_px_s=stats([m[2] for m in matched])['mean'],
                    matched_motion_risk_px=stats([m[1]*m[2]/1000 for m in matched])['mean'],
                    point_exceedance=[float(np.mean([v[i]>threshold for v in vectors]))
                                      for i in range(31)] if vectors else None)
        trial_rows.append(item)
        by_group[item['group']].append(item)
    summaries=[]
    for group, items in by_group.items():
        valid=[x for x in items if x['point_exceedance'] is not None]
        summaries.append(dict(group=group, trials=len(items),
            geometry_trials=len(valid), samples=sum(x['samples'] for x in items),
            geometry_samples=sum(x['geometry_samples'] for x in items),
            measured=sum(x['measured'] for x in items),
            live=sum(x['live'] for x in items), spoof=sum(x['spoof'] for x in items),
            unknown=sum(x['unknown'] for x in items),
            mean_unknown_fraction=float(np.mean([x['unknown_fraction'] for x in items])),
            vertical=stats([x['median_vertical_px'] for x in valid]),
            worst_vertical=stats([x['worst_vertical_px'] for x in valid]),
            point_exceedance=[float(np.mean([x['point_exceedance'][i] for x in valid]))
                              for i in range(31)] if valid else None))
    correlation={}
    for key in ('matched_delta_ms','matched_speed_px_s','matched_motion_risk_px'):
        values=[(x[key],x['matched_vertical_px']) for x in trial_rows
                if x[key] is not None and x['matched_vertical_px'] is not None]
        if len(values)>2 and np.std([v[0] for v in values])>0 and np.std([v[1] for v in values])>0:
            coefficient=float(np.corrcoef(np.asarray(values).T)[0,1])
        else:
            coefficient=None
        correlation[key]=dict(n=len(values), pearson_r=coefficient)
    return dict(trials=trial_rows, groups=summaries, correlations=correlation,
                reasons=dict(Counter(r.get('reason') or '-' for r in rows)),
                vertical_threshold_px=threshold)


def write_csv(path, rows):
    if not rows:
        return
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict))
                             else v for k,v in row.items()})


def bar_svg(path, title, labels, values, units, maximum=None):
    """SVG без дополнительных зависимостей; пропуски не заменяются нулём."""
    width=920
    height=100+len(labels)*30
    maximum=maximum or max([v for v in values if v is not None]+[1])
    parts=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
           '<rect width="100%" height="100%" fill="white"/>',
           f'<text x="20" y="28" font-size="18" font-family="sans-serif">{escape(title)}</text>']
    for i,(label,value) in enumerate(zip(labels,values)):
        y=60+i*30
        parts.append(f'<text x="10" y="{y+14}" font-size="12" font-family="sans-serif">{escape(label)}</text>')
        if value is not None:
            length=600*value/maximum
            parts.append(f'<rect x="200" y="{y}" width="{length:.2f}" height="18" fill="#326b97"/>')
            caption=f'{value:.2f} {units}'
        else:
            length=0
            caption='нет данных'
        parts.append(f'<text x="{208+length:.2f}" y="{y+14}" font-size="12" font-family="sans-serif">{escape(caption)}</text>')
    parts.append('</svg>')
    path.write_text('\n'.join(parts),encoding='utf-8')


def export(folder, result):
    (folder/'summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    write_csv(folder/'trials.csv',result['trials'])
    write_csv(folder/'conditions.csv',result['groups'])
    plots=folder/'plots'
    plots.mkdir(exist_ok=True)
    groups=result['groups']
    labels=[g['group'] for g in groups]
    bar_svg(plots/'vertical.svg','Медиана вертикальной ошибки по попыткам',labels,
            [g['vertical']['median'] for g in groups],'px')
    bar_svg(plots/'unknown.svg','Средняя доля UNKNOWN по попыткам',labels,
            [100*g['mean_unknown_fraction'] for g in groups],'%',100)
    point_rows=[]
    names=[f'{i+1}: {name}' for i,name in enumerate(
        n for n,c in zip(GROUP_NAMES,GROUP_LENGTHS) for _ in range(c))]
    for g in groups:
        rates=g['point_exceedance']
        values=[100*v for v in rates] if rates is not None else [None]*31
        bar_svg(plots/f"points_{g['group']}.svg",'Превышения порога по точкам: '+g['group'],
                names,values,'%',100)
        point_rows.extend(dict(group=g['group'],point=i+1,name=names[i],
                               exceedance_percent=v,geometry_trials=g['geometry_trials'])
                          for i,v in enumerate(values))
    write_csv(folder/'points.csv',point_rows)
