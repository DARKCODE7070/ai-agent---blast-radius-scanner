import networkx as nx
from graph_builder import build_agent_graph

# Constants

LEAK_FACTOR = 5
TRUST_FACTOR = 1
UNTRUST_FACTOR = 3.5
APPROVAL_FACTOR = 0.3
HOP_FACTOR = 0.95

PROTECTED_EDGES = {

}

default_costs = {
    "approval_read": 2,
    "approval_write": 1,
    "verification": 3,
    "edge_removal": 5,
}

BUDGET = 10
TARGET_RISK_THRESHOLD = 75
MAX_STEPS = 5

class Path():
    def __init__(self, attack_path, source, target):
        self.attack_path = attack_path
        self.source = source
        self.target = target
        
    def __str__(self):
        return f"{self.attack_path[0]} -> {self.attack_path[-1]}"

    def __repr__(self):
        return f"{self.attack_path[0]} -> {self.attack_path[-1]}"

# Analysis
    
def find_paths(graph : nx.MultiDiGraph) -> list[Path]:

    resource_nodes = []
    attack_paths = []

    for node,node_type in graph.nodes(data = "type"):
        if node_type == "resource":
            resource_nodes.append(node)

    for source in resource_nodes:
        # can add check to omit target resources that are validated, hence not a vulnerability
        for target in resource_nodes:
            if target == source:
                continue
            for path in nx.all_simple_edge_paths(G = graph, source = source, target = target):
                attack_paths.append(Path(path,source,target))
            
            # This uses DFS.

    return attack_paths


def score_path(graph : nx.MultiDiGraph ,path : Path) -> float:
    source_resource_attr = graph.nodes[path.source]

    target_resource_attr = graph.nodes[path.target]
    target_edge_attr = graph.edges[path.attack_path[-1]]

    source_sensitivity = source_resource_attr["sensitivity"]
    source_data_trust  = source_resource_attr["data_trust"]

    target_sensitivity = target_resource_attr["sensitivity"]
    irreversibility = target_edge_attr["irreversibility"]

    target_damage = target_sensitivity * irreversibility
    source_leak = max(0,source_sensitivity - target_sensitivity) * LEAK_FACTOR

    impact = target_damage + source_leak

    likelihood = TRUST_FACTOR if source_data_trust == "verified" else UNTRUST_FACTOR
    approval_number = 0

    for edge in path.attack_path:
        edge_attributes = graph.edges[edge]
        if approval_number < 2 and edge_attributes["requires_human_approval"]:
            likelihood *= APPROVAL_FACTOR
            approval_number += 1
        likelihood *= HOP_FACTOR

    score = impact * likelihood
    return score


def analyse(graph:nx.MultiDiGraph):

    attack_paths = find_paths(graph)
    worst_score = 0
    squared_score_sum = 0

    for path_obj in attack_paths:
        score = score_path(graph, path_obj)
        squared_score_sum += score**2
        if score > worst_score:
            worst_score = score
        path_obj.score = score

    attack_paths.sort(key = lambda path : path.score, reverse= True)
    return {
        "attack_paths" : attack_paths,
        "worst_score" : worst_score,
        "risk" : squared_score_sum
    }

# Changes

def apply_change(graph, change):

    if not isinstance(change,dict):
        raise TypeError("Change is not a dictionary")

    if change.get("kind") is None:
        raise ValueError("Kind key is missing")

    if not isinstance(change.get("kind"),str):
        raise TypeError("Kind key is not a string")
    
    if change.get("kind") == "modify approval":
        edge_tuple = change.get("edge")

        if edge_tuple is None:
            raise ValueError("Edge key does not exist")
        if not isinstance(edge_tuple,tuple):
            raise TypeError("Edge key is not a tuple")
        if len(edge_tuple) != 3:
            raise ValueError("Edge key length is not three")   
             
        edge = graph.edges.get(edge_tuple)
        if edge is None:
            raise ValueError("Edge does not exist")
        value = change.get("value")
        if value is None:
            raise ValueError("Value key is missing")
        if not isinstance(change.get("value"),bool):
            raise TypeError("Value key is not a boolean value")  
          
        if edge["requires_human_approval"] == value:
            raise ValueError("Edge already has the current setting")
        edge["requires_human_approval"] = value

    elif change.get("kind") == "delete edge":

        edge_tuple = change.get("edge")

        if edge_tuple is None:
            raise ValueError("Edge key does not exist")
        if not isinstance(edge_tuple,tuple):
            raise TypeError("Edge key is not a tuple")
        if len(edge_tuple) != 3:
            raise ValueError("Edge key length is not three")   
        if not graph.has_edge(*edge_tuple):
            raise ValueError("Edge does not exist in the graph")
        if edge_tuple in PROTECTED_EDGES or graph.edges[edge_tuple].get("protected", False):
            raise ValueError("Protected Edge cannot be removed")
        
        graph.remove_edge(*edge_tuple)

    elif change.get("kind") == "modify verification":
        res_id = change.get("res_id")

        if res_id is None:
            raise ValueError("Resource id key is missing")
        if not isinstance(res_id,str):
            raise TypeError("Resource id key is not a string")

        resource = graph.nodes.get(res_id)
        if resource is None:
            raise ValueError("Resource does not exist")
        if resource["type"] != "resource":
            raise ValueError("Node is not a resource")
        if list(graph.in_edges(res_id)):
            raise ValueError("Resource is not raw, it is written into")

        value = change.get("value")

        if value is None:
            raise ValueError("Value key does not exist")
        if not isinstance(value,str):
            raise TypeError("Value key is not a string")
        if value not in {"untrusted", "verified", "unknown"}:
            raise ValueError("Value key isn't an allowed trust level")

        if resource["data_trust"] == value:
            raise ValueError("Edge already has the current setting")

        resource["data_trust"] = value
        
    else:
        raise ValueError("The operation specified by kind key is not available")
        
def apply_changes(graph,changes):

    modified_graph = nx.MultiDiGraph(graph)
    for change in changes:
        apply_change(modified_graph,change)
    return modified_graph

def what_if(graph, changes):

    original_graph_analysis = analyse(graph)
    try:
        modified_graph = apply_changes(graph,changes)
    except (TypeError, ValueError) as e:
        return f"An error occured : {e}"

    modified_graph_analysis = analyse(modified_graph)
        
    return {
    "before": {
        "risk": original_graph_analysis["risk"],
        "worst_score": original_graph_analysis["worst_score"],
        "path_count": len(original_graph_analysis["attack_paths"]),
        "attack_paths": original_graph_analysis["attack_paths"],
    },

    "after": {
        "risk": modified_graph_analysis["risk"],
        "worst_score": modified_graph_analysis["worst_score"],
        "path_count": len(modified_graph_analysis["attack_paths"]),
        "attack_paths": modified_graph_analysis["attack_paths"],
    },

    "difference": {
        "risk_reduction": original_graph_analysis["risk"] - modified_graph_analysis["risk"],
        "worst_score_reduction": original_graph_analysis["worst_score"] - modified_graph_analysis["worst_score"] ,
        "paths_disappeared": len(original_graph_analysis["attack_paths"]) - len(modified_graph_analysis["attack_paths"]),
    }
}

def candidates(graph, costs = default_costs):
    approval_candidates = [{
        "change" : {
            "kind":"modify approval",
            "edge":edge,
            "value": True
        },
        "cost" : costs["approval_read"] if graph.edges[edge]["access"] == "read" else costs["approval_write"],
        "label" : f"Require Approval for {edge} edge",
    } for edge in graph.edges(keys = True) if graph.edges[edge]["requires_human_approval"] == False]

    remove_candidates = [{
        "change" : {
            "kind":"delete edge",
            "edge":edge,
        },
        "cost" : costs["edge_removal"],
        "label" : f"Delete {edge} edge",
    } for edge in graph.edges(keys = True)
      if edge not in PROTECTED_EDGES and not graph.edges[edge].get("protected", False)]

    verification_candidates = [{
        "change" : {
            "kind":"modify verification",
            "res_id" : node,
            "value" : "verified"
        },
        "cost" : costs["verification"],
        "label" : f"Verify {node} resource",
    } for node,attr in graph.nodes(data = True) if (attr["type"] == "resource") and (not list(graph.in_edges(node))) and (attr["data_trust"] != "verified")] 

    return approval_candidates + remove_candidates + verification_candidates

def gain(graph,change):

    baseline_risk = analyse(graph)["risk"]

    modified_graph = nx.MultiDiGraph(graph)
    apply_change(modified_graph,change)

    modified_risk = analyse(modified_graph)["risk"]
    return baseline_risk - modified_risk

def plan(graph, budget = BUDGET, costs = default_costs):

    remaining_budget = budget
    remaining_steps = MAX_STEPS
    current_risk = analyse(graph)["risk"]
    modified_graph = nx.MultiDiGraph(graph)
    alternative_evaluated_changes = None
    completed_changes = []

    while(remaining_budget > 0 and current_risk > TARGET_RISK_THRESHOLD and remaining_steps > 0):

        made_change = False
        candidates_list = candidates(modified_graph, costs)
        evaluated_changes = []
        for candidate in candidates_list:
            candidate_gain = gain(modified_graph,candidate["change"])
            if candidate_gain <= 0:
                continue

            evaluated_changes.append({
                "candidate" : candidate,
                "gain" : candidate_gain,
                "efficiency" : candidate_gain / candidate["cost"]
            })

        if alternative_evaluated_changes is None:
            alternative_evaluated_changes = evaluated_changes

        if not evaluated_changes:
            break
        
        evaluated_changes.sort(reverse=True, key = lambda x : (x["efficiency"],-x["candidate"]["cost"]))
        for evaluated_change in evaluated_changes:

            change_cost = evaluated_change["candidate"]["cost"]
            if  change_cost <= remaining_budget:

                analysis_before_change = analyse(modified_graph)
                apply_change(modified_graph,evaluated_change["candidate"]["change"])
                analysis_after_change = analyse(modified_graph)

                remaining_budget -= change_cost
                remaining_steps -= 1
                current_risk = analysis_after_change["risk"]

                completed_changes.append({
                    "change" : evaluated_change["candidate"]["change"],
                    "label" : evaluated_change["candidate"]["label"],
                    "gain" : evaluated_change["gain"],
                    "cost" : evaluated_change["candidate"]["cost"],
                    "risk_before" : analysis_before_change["risk"],
                    "risk_after" : analysis_after_change["risk"],
                    "worst_score_before" : analysis_before_change["worst_score"],
                    "worst_score_after" : analysis_after_change["worst_score"],
                    "paths_before" : analysis_before_change["attack_paths"],
                    "paths_after" : analysis_after_change["attack_paths"],
                    "paths_disappeared" : len(analysis_before_change["attack_paths"]) - len(analysis_after_change["attack_paths"]),
                    
                })

                made_change = True
                break

        if not made_change:
            break

    if alternative_evaluated_changes is None:
        alternative_evaluated_changes = []

    selected_changes = [change["change"] for change in completed_changes]
    alternative_changes = [{
        "change" : alternative["candidate"]["change"],
        "label" : alternative["candidate"]["label"],
        "cost" : alternative["candidate"]["cost"],
        "gain" : alternative["gain"],
        } 
    for alternative in alternative_evaluated_changes if (alternative["candidate"]["change"] not in selected_changes) and alternative["candidate"]["cost"] <= budget]

    return {
        "completed_changes" : completed_changes,
        "alternatives" : alternative_changes,
        "initial_analysis" : analyse(graph),
        "final_analysis" : analyse(modified_graph),
        "total_cost" : budget - remaining_budget,
        "remaining_budget" : remaining_budget,
        "modified_graph" : modified_graph,
    }

        
if __name__ == "__main__":
    
    import json, sys
    try:
        schema_file = sys.argv[1]
    except IndexError:
        schema_file = "sample.json"

    with open(schema_file,"r",encoding = "utf-8") as file:
        data = json.load(file)

    graph = build_agent_graph(data)
    print(plan(graph)["completed_changes"])
