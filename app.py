import os
import sys
import osmnx as ox
import networkx as nx
from flask import Flask, request, jsonify
from flask_cors import CORS

app = Flask(__name__)
CORS(app)  # Enable Cross-Origin Resource Sharing for the Android App

# --- 1. GLOBAL VARIABLES ---
G = None
MAP_FILE = "kolkata.graphml"

# --- 2. LOAD MAP DATA ---
def load_map():
    global G
    print("--- INITIALIZING MAP ENGINE ---")
    
    if os.path.exists(MAP_FILE):
        print(f"Loading map from {MAP_FILE}...")
        G = ox.load_graphml(MAP_FILE)
    else:
        print("Map file not found. Downloading fresh data for Kolkata...")
        print("This might take a minute...")
        try:
            # Download the Drive network
            # You can change "Kolkata, India" to any city you want
            G = ox.graph_from_place("Kolkata, India", network_type='drive')
            
            # Add speeds and travel times (Critical for routing)
            G = ox.add_edge_speeds(G)
            G = ox.add_edge_travel_times(G)
            
            # Save it so we don't have to download again on this server instance
            ox.save_graphml(G, MAP_FILE)
            print("Map downloaded and saved successfully.")
        except Exception as e:
            print(f"CRITICAL ERROR: Failed to download map. {e}")
            return

    print("--- MAP ENGINE READY ---")

# Attempt to load map immediately on startup
# This helps Gunicorn workers have the map ready before the first request
try:
    if G is None:
        load_map()
except Exception as e:
    print(f"Startup load warning: {e}")

# --- 3. HELPER: RESOLVE INPUT ---
def resolve_node(input_str):
    """
    Intelligently decides if input is "22.57, 88.36" (GPS) or "Park Street" (Name)
    Returns the nearest Node ID in the graph.
    """
    try:
        # Case A: Coordinates "lat, lon"
        if "," in input_str and any(c.isdigit() for c in input_str):
            parts = input_str.split(',')
            if len(parts) == 2:
                lat = float(parts[0].strip())
                lon = float(parts[1].strip())
                # ox.nearest_nodes takes (G, X=lon, Y=lat)
                return ox.nearest_nodes(G, X=lon, Y=lat)
        
        # Case B: Place Name
        else:
            # Add context to help search if it's just a generic name
            query = input_str if "Kolkata" in input_str or "India" in input_str else f"{input_str}, Kolkata, India"
            lat, lon = ox.geocode(query)
            return ox.nearest_nodes(G, X=lon, Y=lat)
            
    except Exception as e:
        print(f"Error resolving {input_str}: {e}")
        return None

# --- 4. DIJKSTRA ALGORITHM ---
def get_shortest_path(graph, start_node, end_node, weight='travel_time'):
    try:
        # Using NetworkX's optimized Dijkstra implementation
        route = nx.shortest_path(graph, start_node, end_node, weight=weight)
        return route
    except nx.NetworkXNoPath:
        return None
    except Exception as e:
        print(f"Pathfinding error: {e}")
        return None

# --- 5. API ENDPOINTS ---

@app.route('/health', methods=['GET'])
def health_check():
    """Simple endpoint to check if server is alive and map is loaded."""
    return jsonify({'status': 'healthy', 'map_loaded': G is not None})

@app.route('/api/get_route', methods=['POST'])
def get_route():
    # Fail-safe: Ensure map is loaded
    if G is None: 
        load_map()
        if G is None:
             return jsonify({'status': 'error', 'message': 'Server Error: Map failed to initialize'}), 500
    
    data = request.json
    if not data:
        return jsonify({'status': 'error', 'message': 'No JSON data received'}), 400

    start_input = data.get('start')
    end_input = data.get('end')
    
    # Default to quickest (time), allow shortest (distance)
    route_type = data.get('route_type', 'quickest') 
    weight_attr = 'travel_time' if route_type == 'quickest' else 'length'
    
    if not start_input or not end_input:
        return jsonify({'status': 'error', 'message': 'Missing start or end location'})

    # 1. Find Nodes
    start_node = resolve_node(start_input)
    end_node = resolve_node(end_input)
    
    if not start_node or not end_node:
        return jsonify({'status': 'error', 'message': 'Could not find one of the locations'})
    
    # 2. Calculate Route
    route_nodes = get_shortest_path(G, start_node, end_node, weight=weight_attr)
    
    if not route_nodes:
        return jsonify({'status': 'error', 'message': 'No road connection found between these points'})
    
    # 3. Format Data for Android
    path_coords = []
    total_time_seconds = 0
    total_dist_meters = 0
    
    for i in range(len(route_nodes)):
        # Get coordinates of the current node
        node_data = G.nodes[route_nodes[i]]
        path_coords.append([node_data['y'], node_data['x']]) # Send as [Lat, Lon]
        
        # Calculate cost to next node
        if i < len(route_nodes) - 1:
            u = route_nodes[i]
            v = route_nodes[i+1]
            
            # Get edge data (road info)
            # MultiDiGraph can have multiple edges between nodes; we take the minimal one
            edge_data = G.get_edge_data(u, v)
            if edge_data:
                # Find the specific edge that minimizes our weight attribute
                best_edge = min(edge_data.values(), key=lambda x: x.get(weight_attr, float('inf')))
                
                total_time_seconds += best_edge.get('travel_time', 0)
                total_dist_meters += best_edge.get('length', 0)

    return jsonify({
        'status': 'success',
        'path_coords': path_coords,
        'time_min': round(total_time_seconds / 60), # Convert seconds to minutes
        'distance_km': round(total_dist_meters / 1000, 2) # Convert meters to km
    })

if __name__ == '__main__':
    # Local testing configuration
    # When running on Render, Gunicorn handles the port, but this helps for local runs
    port = int(os.environ.get("PORT", 5000))
    app.run(debug=True, host='0.0.0.0', port=port)
