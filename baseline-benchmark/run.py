"""Explicit adaptation and baseline requests; run never reads native artifacts."""
import argparse
import importlib.metadata
import itertools
import os
from pathlib import Path
import platform
import time
from collections import Counter
from common.contracts import ContractError, integer, validate_input
from common.io import ROOT, code_identity, digest, new_directory, read_json, write_json
from common.partition import conditioning, make_partition

TREATMENTS = ['ORG-PARENT', 'LEIDEN-CALL', 'TFIDF-KM-ID', 'RAND-BAL-K', 'RAND-SIZE']


def versions(names):
    result = {}
    for name in names:
        try:
            result[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            result[name] = None
    return result


def run_requests(data, treatments, ks, seeds, condition=None, output=None, *, prepared_text=None, execution_context=None):
    validate_input(data)
    n = len(data['entities'])
    code = code_identity()
    fitted = prepared_text
    text_error = None
    results = []
    for treatment in treatments:
        grid = [(None, None)] if treatment == 'ORG-PARENT' else list(itertools.product(ks or [None], seeds or [None])) if treatment in ('TFIDF-KM-ID', 'RAND-BAL-K') else [(None, seed) for seed in seeds or [None]]
        for k, seed in grid:
            started = time.perf_counter()
            names = [] if treatment == 'ORG-PARENT' else ['numpy', 'igraph', 'leidenalg'] if treatment == 'LEIDEN-CALL' else ['numpy', 'scipy', 'scikit-learn', 'threadpoolctl'] if treatment == 'TFIDF-KM-ID' else ['numpy']
            dependencies = versions(names)
            params = {'K': k, 'seed': seed}
            if treatment == 'TFIDF-KM-ID':
                params.update(init='k-means++', n_init=10, algorithm='lloyd', max_iter=300, tol=1e-4, tf='1+ln(count)', idf='ln((1+n)/(1+df))+1', norm='l2', dtype='float64')
            elif treatment == 'LEIDEN-CALL':
                params.update(objective='ModularityVertexPartition', initial_membership='singleton', weights='Aij+Aji, binary directed A', n_iterations=-1, max_comm_size=0)
            capacities = None
            preparation_error = None
            if treatment == 'RAND-SIZE':
                try:
                    if condition is None:
                        raise ContractError('RAND-SIZE requires --conditioning')
                    capacities = conditioning(data, condition)
                    params.update(conditioning_candidate_id=condition['candidate_id'], conditioning_digest=digest(condition), capacities=capacities)
                except (ValueError, KeyError, TypeError) as exc:
                    preparation_error = str(exc)
            request = {'input_id': data['input_id'], 'treatment': treatment, 'parameters': params, 'code_digest': code, 'dependencies': dependencies, 'python': platform.python_version(), 'numeric_threads': 1}
            if execution_context is not None:
                request['execution_context'] = execution_context
            request_id = digest(request)
            if output:
                destination = Path(output) / treatment / request_id[:16]
            else:
                folder = {'ORG-PARENT': 'org_parent', 'LEIDEN-CALL': 'leiden_call', 'TFIDF-KM-ID': 'tfidf_km_id', 'RAND-BAL-K': 'random_controls/balanced', 'RAND-SIZE': 'random_controls/size'}[treatment]
                destination = ROOT / folder / data['language'] / data['project'] / 'output' / request_id[:16]
            destination = new_directory(destination)
            run = dict(schema_version='mono2micro-baseline-run-v1', request_id=request_id, candidate_id=None, input_id=data['input_id'], population_id=data['population_id'], artifact_set_id=data['artifact_set_id'], language=data['language'], project=data['project'], treatment=treatment, parameters=params, k_requested=k, k_actual=None, seed=seed, cluster_sizes=None, status='algorithm_error', reason=None, identity=request, warnings=[], diagnostics={})
            try:
                if not n:
                    run.update(status='input_unavailable', reason='empty_population')
                else:
                    if preparation_error:
                        raise ContractError(preparation_error)
                    if treatment != 'ORG-PARENT':
                        integer(seed, 'seed', 0, 2**31 - 1)
                    if treatment in ('TFIDF-KM-ID', 'RAND-BAL-K'):
                        integer(k, 'K', 1, n)
                    if any(v is None for v in dependencies.values()):
                        raise ModuleNotFoundError('Missing numerical dependency: ' + str(dependencies))
                    labels, diagnostics = None, {}
                    if treatment == 'ORG-PARENT':
                        from org_parent.run import run as algorithm
                        labels, diagnostics = algorithm(data)
                    elif treatment == 'LEIDEN-CALL':
                        if data['calls']['state'] == 'invalid':
                            run.update(status='input_invalid', reason='invalid_call_mapping')
                        elif data['calls']['state'] == 'unavailable' or not data['calls']['scan_complete']:
                            run.update(status='input_unavailable', reason='call_channel_unavailable')
                        else:
                            from leiden_call.run import run as algorithm
                            labels, diagnostics = algorithm(data, seed)
                    elif treatment == 'TFIDF-KM-ID':
                        if any(e['lexical']['state'] == 'unavailable' for e in data['entities']):
                            run.update(status='input_unavailable', reason='lexical_row_unavailable')
                        else:
                            from tfidf_km_id.run import fit_text, run as algorithm
                            if fitted is None and text_error is None:
                                try:
                                    fitted, vocabulary = fit_text(data)
                                except ValueError as exc:
                                    text_error = str(exc)
                            if text_error:
                                run.update(status='input_unavailable', reason=text_error)
                            else:
                                from threadpoolctl import threadpool_limits, threadpool_info
                                with threadpool_limits(limits=1):
                                    labels, diagnostics = algorithm(fitted, k, seed)
                                    diagnostics['threadpools'] = threadpool_info()
                                if any(e['lexical']['state'] == 'partial' for e in data['entities']):
                                    run['warnings'].append('partial_lexical_observations_retained')
                    else:
                        from random_controls.run import allocate, balanced
                        labels, diagnostics = allocate(n, balanced(n, k) if treatment == 'RAND-BAL-K' else capacities, seed)
                    if labels is not None:
                        partition = make_partition(data, treatment, request_id, labels)
                        sizes = Counter(r['cluster_id'] for r in partition['assignments'])
                        run.update(candidate_id=partition['candidate_id'], status='valid_degenerate' if diagnostics.get('degenerate') else 'success', k_actual=len(sizes), cluster_sizes=[sizes[i] for i in sorted(sizes)], diagnostics=diagnostics)
                        write_json(destination / 'partition.json', partition)
            except ContractError as exc:
                run.update(status='invalid_configuration', reason=str(exc))
            except (ImportError, OSError) as exc:
                run.update(status='dependency_unavailable', reason=str(exc))
            except Exception as exc:
                run.update(status='algorithm_error', reason=type(exc).__name__ + ': ' + str(exc))
            run['elapsed_seconds'] = time.perf_counter() - started
            write_json(destination / 'run.json', run)
            results.append({'path': str(destination.resolve()), **run})
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=ROOT / 'config.yaml')
    sub = parser.add_subparsers(dest='command', required=True)
    adapt_parser = sub.add_parser('adapt')
    adapt_parser.add_argument('--language', required=True, choices=['java', 'javascript', 'go', 'python'])
    adapt_parser.add_argument('--project', required=True)
    adapt_parser.add_argument('--subjects', type=Path, default=ROOT / 'subjects.json')
    adapt_parser.add_argument('--output', type=Path)
    runner = sub.add_parser('run')
    runner.add_argument('--input', type=Path, required=True)
    runner.add_argument('--treatments', nargs='+', choices=TREATMENTS, required=True)
    runner.add_argument('--k', nargs='+', type=int)
    runner.add_argument('--seeds', nargs='+', type=int)
    runner.add_argument('--conditioning', type=Path)
    runner.add_argument('--output', type=Path)
    args = parser.parse_args()
    import yaml
    with open(args.config, encoding='utf-8') as f:
        config = yaml.safe_load(f)
    if config.get('numeric_threads') != 1:
        parser.error('This implementation fixes numeric_threads=1')
    for variable in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'VECLIB_MAXIMUM_THREADS', 'NUMEXPR_NUM_THREADS'):
        os.environ[variable] = '1'
    if args.command == 'adapt':
        matches = [s for s in read_json(args.subjects)['subjects'] if (s['language'], s['project']) == (args.language, args.project)]
        if len(matches) != 1:
            parser.error('Expected exactly one configured selected subject')
        from adapter.build import adapt
        result = adapt(matches[0], config, args.output)
        print(__import__('json').dumps(result, ensure_ascii=False))
        return 0 if result['status'] == 'success' else 1
    if args.k and not set(args.treatments) & {'TFIDF-KM-ID', 'RAND-BAL-K'}:
        parser.error('K is unsupported for these treatments (RAND-SIZE derives its K)')
    if args.seeds and args.treatments == ['ORG-PARENT']:
        parser.error('ORG-PARENT has no seed')
    if args.conditioning and 'RAND-SIZE' not in args.treatments:
        parser.error('--conditioning requires RAND-SIZE')
    results = run_requests(read_json(args.input), args.treatments, args.k, args.seeds, read_json(args.conditioning) if args.conditioning else None, args.output)
    for result in results:
        print(__import__('json').dumps({k: result[k] for k in ('treatment', 'status', 'reason', 'k_actual', 'request_id', 'path')}))
    return 0 if all(r['status'] in ('success', 'valid_degenerate') for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
