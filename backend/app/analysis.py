from collections import Counter

import duckdb

RANK_NAMES = {5: '王者', 4: '宗师+', 0: '大师+', 1: '钻石+', 2: '翡翠+', 3: '铂金+', 6: '黄金+'}


def query_boards(path, sql, parameters):
    with duckdb.connect(config={'threads': '2', 'memory_limit': '768MB'}) as db:
        result = db.execute(sql, [str(path), *parameters])
        columns = [c[0] for c in result.description]
        return [dict(zip(columns, row, strict=True)) for row in result.fetchall()]


def emblem_options(path, patch, emblem, level, rank, locked, minimum):
    return query_boards(path, '''
        WITH filtered AS (
            SELECT placement, unit_ids, list_distinct(list_transform(
                list_filter(wearers, w -> w.item_id = $2), w -> w.unit_id)) AS holders
            FROM read_parquet($1) WHERE patch = $3 AND ($4 = 0 OR level = $4)
                AND ($5 = 0 OR (rank & $5) != 0) AND list_has_all(unit_ids, $6)
        ), results AS (
            SELECT placement, unit_ids, unnest(holders) AS holder FROM filtered
        )
        SELECT holder, count(*) AS samples, round(avg(placement), 2) AS avg_place,
            avg((placement <= 4)::INT) AS top4, avg((placement = 1)::INT) AS win_rate,
            arg_max(unit_ids, sample_count) AS example
        FROM (
            SELECT *, count(*) OVER (PARTITION BY holder, unit_ids) AS sample_count FROM results
        ) GROUP BY holder HAVING count(*) >= $7 ORDER BY avg_place, samples DESC, holder LIMIT 20
    ''', [emblem, patch, level, rank, locked, minimum])


def observed_variants(path, patch, board, locked, level, rank, minimum, emblem='', carrier='',
                      required_trait='', trait_level=0):
    return query_boards(path, '''
        WITH outcomes AS (
            SELECT unit_ids AS units, placement, list_filter(unit_ids, u -> NOT list_contains($2, u)) AS add,
                list_filter($2::VARCHAR[], u -> NOT list_contains(unit_ids, u)) AS remove
            FROM read_parquet($1) WHERE patch = $3 AND level = $4
                AND ($5 = 0 OR (rank & $5) != 0) AND list_has_all(unit_ids, $6)
                AND ($8 = '' OR len(list_filter(wearers, w -> w.item_id = $8 AND w.unit_id = $9)) > 0)
                AND ($10 = '' OR len(list_filter(traits, t -> t.trait_id = $10 AND t.tier >= $11)) > 0)
        )
        SELECT units, add, remove, count(*) AS samples, round(avg(placement), 2) AS avg_place,
            avg((placement <= 4)::INT) AS top4, avg((placement = 1)::INT) AS win_rate
        FROM outcomes WHERE len(add) + len(remove) <= 5
        GROUP BY units, add, remove HAVING count(*) >= $7
        ORDER BY len(add) + len(remove), samples DESC, avg_place, units LIMIT 16
    ''', [board, patch, level, rank, locked, minimum, emblem, carrier, required_trait, trait_level])


def active_traits(catalog, board, emblem=None, carrier=None):
    units = {u['id']: u for u in catalog['units']}
    count = Counter(trait for unit_id in set(board) for trait in units.get(unit_id, {}).get('traits', []))
    if emblem and carrier in board and emblem not in units.get(carrier, {}).get('traits', []):
        count[emblem] += 1
    return {row['id']: level for row in catalog['traits'] if (
        level := max((n for n in row['breakpoints'] if n <= count[row['id']]), default=0))}


def trait_changes(catalog, before, after):
    return [{'id': row['id'], 'name': row['name'], 'before': before.get(row['id'], 0),
             'after': after.get(row['id'], 0)} for row in catalog['traits']
            if before.get(row['id'], 0) != after.get(row['id'], 0)]
