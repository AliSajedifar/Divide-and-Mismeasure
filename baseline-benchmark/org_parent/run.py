from pathlib import PurePosixPath


def run(data):
    labels = [str(PurePosixPath(e['path']).parent) for e in data['entities']]
    return labels, {'grouping': 'full_repository_relative_parent', 'root_label': '.'}
