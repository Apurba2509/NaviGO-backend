import os
import sys
import heapq
import osmnx as ox
import networkx as nx
from flask import Flask, request, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)

# --- 1. GLOBAL VARIABLES ---
G = None

# --- 2. LOAD MAP DATA (Runs once when server starts) ---
def load_map():
    global G
    map_file = "kolkata.graphml"
    
    if os.path.exists(map_file):
        print("Loading map from file...")
        G = ox.load_graphml(map_file)
    else:
        print("Downloading map data... (This happens only once)")
        # Download the Drive network for Kolkata
        try:
            G = ox.graph_from_place("Kolkata, India", network_type='drive')
            
            # Add speeds and travel times (Critical for "Time" calculation)
            G = ox.add_edge_speeds(G)
            G = ox.add_edge_travel_times(G)
            
            # Save it so we don't download again
            ox.save_graphml(G, map_file)
        except Exception as e:
            print(f"Error downloading map: {e}")
            # In production, you might want to exit or handle this gracefully
            return

    print("Map Ready!")

# --- 3. DIJKSTRA ALGORITHM ---
def get_shortest_path(graph, start_node, end_node, weight='travel_time'):
    try:
        # NetworkX has a highly optimized Dijkstra built-in
        # We use this instead of writing it manually for max speed
        route = nx.shortest_path(graph, start_node, end_node, weight=weight)
        return route
    except nx.NetworkXNoPath:
        return None
    except Exception as e:
        print(f"Pathfinding error: {e}")
        return None

# --- 4. HELPER: RESOLVE INPUT ---
def resolve_node(input_str):
    """
    Decides if input is "22.57, 88.36" (GPS) or "Park Street" (Name)
    Returns the nearest Node ID in the graph.
    """
    try:
        # Case A: Input is coordinates "lat, lon"
        if "," in input_str and any(c.isdigit() for c in input_str):
            lat, lon = map(float, input_str.split(','))
            return ox.nearest_nodes(G, X=lon, Y=lat)
        
        # Case B: Input is a Name
        else:
            # Add context to help search
            query = input_str if "Kolkata" in input_str else f"{input_str}, Kolkata, India"
            lat, lon = ox.geocode(query)
            return ox.nearest_nodes(G, X=lon, Y=lat)
    except Exception as e:
        print(f"Error resolving {input_str}: {e}")
        return None

# --- 5. API ENDPOINT ---
@app.route('/api/get_route', methods=['POST'])
def get_route():
    if G is None: 
        load_map()
        if G is None:
             return jsonify({'status': 'error', 'message': 'Map failed to load'})
    
    data = request.json
    start_input = data.get('start')
    end_input = data.get('end')
    
    if not start_input or not end_input:
        return jsonify({'status': 'error', 'message': 'Missing start or end location'})

    start_node = resolve_node(start_input)
    end_node = resolve_node(end_input)
    
    if not start_node or not end_node:
        return jsonify({'status': 'error', 'message': 'Location not found'})
    
    # Calculate Route
    route_nodes = get_shortest_path(G, start_node, end_node)
    
    if not route_nodes:
        return jsonify({'status': 'error', 'message': 'No road connection found'})
    
    # Extract Coordinates for the Phone to draw
    path_coords = []
    total_time_seconds = 0
    total_dist_meters = 0
    
    for i in range(len(route_nodes)):
        # Add coord
        node_data = G.nodes[route_nodes[i]]
        path_coords.append([node_data['y'], node_data['x']]) # [Lat, Lon]
        
        # Add time/dist (if not last node)
        if i < len(route_nodes) - 1:
            u = route_nodes[i]
            v = route_nodes[i+1]
            # Handle potential missing edge data safely
            edge_data_list = G.get_edge_data(u, v)
            if edge_data_list:
                 # MultiDiGraph can have multiple edges, usually key 0 is fine, but taking the shortest/fastest is safer
                 # For simplicity, taking the first edge or the one with min weight if we want to be precise
                 edge_data = edge_data_list[0] 
                 total_time_seconds += edge_data.get('travel_time', 0)
                 total_dist_meters += edge_data.get('length', 0)

    return jsonify({
        'status': 'success',
        'path_coords': path_coords,
        'time_min': round(total_time_seconds / 60),
        'distance_km': round(total_dist_meters / 1000, 2)
    })

# Health check endpoint for Render
@app.route('/health', methods=['GET'])
def health_check():
    return jsonify({'status': 'healthy', 'map_loaded': G is not None})

if __name__ == '__main__':
    # Check if map file exists, if not, download it immediately on startup
    if G is None:
        load_map()
    
    # Get the PORT from the operating system (Render sets this)
    port = int(os.environ.get("PORT", 10000))
    app.run(host='0.0.0.0', port=port)
