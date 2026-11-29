from ..contracts import Candidate, require, fields, artifact_role

def read(run, store):
    data = store.json(run["artifacts"]["assignment"])
    fields(data, {'partitions': list}, 'INVALID_MSEXTRACTOR_FORMAT')
    require(data.get("level") == "class" and isinstance(data.get("partitions"), list), "INVALID_MSEXTRACTOR_FORMAT")
    if "axis" in run["artifacts"]:
        axis_data = store.json(artifact_role(run['artifacts'], 'axis')); fields(axis_data, {'entries': list}, 'INVALID_MSEXTRACTOR_AXIS')
        axis = axis_data['entries']
        for row in axis: fields(row, {'native_alias': str}, 'INVALID_MSEXTRACTOR_AXIS')
        check = store.json(artifact_role(run['artifacts'], 'axis_check'))
        fields(check, {'class_calls.parquet': dict}, 'INVALID_MSEXTRACTOR_AXIS_CHECK')
        require('index' in check['class_calls.parquet'], 'MSEXTRACTOR_AXIS_INDEX_NOT_AVAILABLE', status='UNAVAILABLE')
        fields(check['class_calls.parquet'], {'index': list}, 'INVALID_MSEXTRACTOR_AXIS_CHECK')
        require(check["class_calls.parquet"]["index"] == [x["native_alias"] for x in axis], "NATIVE_AXIS_ALIGNMENT_MISMATCH")
    for partition in data['partitions']:
        fields(partition, {'name': (str, int), 'classes': list}, 'INVALID_MSEXTRACTOR_PARTITION')
        require(all(isinstance(n, str) for n in partition['classes']), 'INVALID_NATIVE_NAME')
    require(len({str(p['name']) for p in data['partitions']}) == len(data['partitions']), 'DUPLICATE_NATIVE_GROUP')
    values = [(name, str(p["name"]), None) for p in data["partitions"] for name in p["classes"]]
    return [Candidate("selected", values, metadata={"selection_policy": "SAVED_NATIVE_SELECTED", "declared_slots": [str(p["name"]) for p in data["partitions"]]})]
