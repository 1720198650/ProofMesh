"""Public arithmetic fixture used by the CLI and HTTP demo."""

TASK = "even_sum_bound"
MODULE = "Conjectures.Demo.EvenSumBound"


def seed_demo(service):
    if any(t["task_id"] == TASK for t in service.list_tasks()):
        return service.get_task_overview(TASK)
    return service.create_task(
        MODULE, "2 + 2 ≤ 8", task_id=TASK, root_node_id="demo_root",
        child_specs=[{"node_id": "sub_1", "statement": "2 + 2 ≤ 6"},
                     {"node_id": "sub_2", "statement": "6 ≤ 8"}],
        glue_proof="by\n  exact Nat.le_trans sub_1 sub_2",
    )
