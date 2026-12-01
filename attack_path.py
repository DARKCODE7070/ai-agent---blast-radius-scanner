import networkx as nx
from graph_builder import build_agent_graph

def attack_path_finder(graph):

    resource_nodes = []
    agent_nodes = []
    attack_paths = {}

    for node,type in graph.nodes(data = "type"):
        if type == "resource":
            resource_nodes.append(node)
        elif type == "agent":
            agent_nodes.append(node)

    for source in resource_nodes:
        for target in resource_nodes:
            if target == source:
                continue
            path = nx.all_simple_edge_paths(G = graph, source = source, target = target)
            # This uses DFS.
            path = list(path)
            if not path:
                continue
            attack_paths[f"{source} -> {target}"]  = {
                "paths" : path
            }

    return attack_paths

def attack_path_scorer(graph,path):
    source_resource_attr = graph.nodes[path[0][0]]

    target_resource_attr = graph.nodes[path[-1][1]]
    target_edge_attr = graph.edges[path[-1]]

    source_sensitivity = source_resource_attr["sensitivity"]
    source_data_trust  = source_resource_attr["data_trust"]

    target_sensitivity = target_resource_attr["sensitivity"]
    irreversibility = target_edge_attr["irreversibility"]

    target_damage = target_sensitivity * irreversibility
    source_leak = max(0,source_sensitivity - target_sensitivity) * 5

    impact = target_damage + source_leak

    likelihood = 1 if source_data_trust == "verified" else 3.5

    for edge in path:
        edge_attributes = graph.edges[edge]
        if edge_attributes["requires_human_approval"]:
            likelihood *= 0.3

        likelihood *= 0.95

    score = impact * likelihood
    return round(score,4)

def attack_path_modifier(graph, modifications : list):
    modified_graph = nx.MultiDiGraph(graph)
    for modification in modifications:
        if not isinstance(modification,tuple):
            return -1
        
        if modification[0].lower() == "remove edge" and len(modification[1]) == 3:
            target_edge = modified_graph.edges.get((modification[1][0],modification[1][1],modification[1][2]))
            if target_edge is not None:
                modified_graph.remove_edge(modification[1][0],modification[1][1],key = modification[1][2])
            else:
                return -1
        elif modification[0].lower() == "modify approval" and len(modification) == 3 and len(modification[1]) == 3:
            target_edge = modified_graph.get_edge_data(modification[1][0],modification[1][1],key = modification[1][2])
            if target_edge is not None and isinstance(modification[2],bool):
                target_edge["requires_human_approval"] = modification[2]
            else:
                return -1
        
        elif modification[0].lower() == "modify verification" and len(modification) == 3:
            resource_attr = modified_graph.nodes.get(modification[1])
            if resource_attr is not None and modification[2].lower() in {"verified","unknown","untrusted"}:
                resource_attr["data_trust"] = modification[2].lower()
            else:
                return -1
        else:
            return -1

    attack_paths = attack_path_finder(modified_graph)
    
    attack_paths_scores = []
    for item in attack_paths.values():
        for path in item["paths"]:
            attack_paths_scores.append(attack_path_scorer(modified_graph,path))
        item["scores"] = attack_paths_scores
        attack_paths_scores = []

    # print(f"The updated attack paths and scores are {attack_paths}\n")
    return modified_graph

if __name__ == "__main__":
    import json, sys
    try:
        schema_file = sys.argv[1]
    except IndexError:
        schema_file = "sample.json"

    with open(schema_file,"r",encoding = "utf-8") as file:
        data = json.load(file)

    graph = build_agent_graph(data)

    print(attack_path_modifier(graph, [("modify verification","support_tickets","verified"),("modify approval",("procurement_agent","supplier_orders","suppliers.submit_order"),False),("remove edge",("order_agent","orders_db","orders.cancel_and_refund"))]))