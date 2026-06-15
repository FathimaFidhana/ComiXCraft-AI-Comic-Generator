import os
import json
from flask import Flask, render_template, request, jsonify, session, Response, stream_with_context, send_from_directory
from dotenv import load_dotenv
import time
import requests
from werkzeug.utils import secure_filename


# Import functions from dasan.py
from dasan import generate_comic_panels, generate_comic_panels_stream, StartComicGeneration, poll_comic_generation, get_html_screen_play

# Load environment variables
load_dotenv()

app = Flask(__name__)

app.secret_key = os.environ.get('SECRET_KEY', 'dev-secret-key')
app.config['UPLOAD_FOLDER'] = 'static/generated'
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# Add a warning if using the default secret key in production
if app.secret_key == 'dev-secret-key' and os.environ.get('FLASK_ENV') == 'production':
    print("WARNING: Using default secret key in production environment!")

# Add a debug route to check if the server is accessible
@app.route('/debug', methods=['GET'])
def debug():
    """Debug endpoint to check if the server is accessible."""
    return jsonify({
        'status': 'success',
        'message': 'Server is accessible',
        'remote_addr': request.remote_addr,
        'headers': dict(request.headers)
    })

@app.route('/', methods=['GET'])
def index():
    """Render the main page with the prompt input form."""
    return render_template('index.html')

@app.route('/test', methods=['GET'])
def test():
    try:
        # Generate the screenplay HTML
        screenplay_path = os.path.join('screenplays/sp', 'sp.html')
        with open(screenplay_path, 'r') as file:
            screenplay_html = file.read()

        # Create a unique folder for this comic
        comic_id = f"comic_{int(time.time())}"
        comic_folder = os.path.join('screenplays', comic_id)
        images_folder = os.path.join(comic_folder, 'images')
        
        os.makedirs(comic_folder, exist_ok=True)
        os.makedirs(images_folder, exist_ok=True)
        
        # Extract image URLs from the screenplay HTML
        image_urls = extract_image_urls(screenplay_html)
        print(f"Found {len(image_urls)} image URLs: {image_urls}")
        
        # Download and save images
        saved_images = []
        for i, img_url in enumerate(image_urls):
            try:
                # Make sure URL is properly formatted
                if not img_url.startswith(('http://', 'https://')):
                    if img_url.startswith('./'):
                        # Handle relative paths in the HTML
                        img_url = os.path.join('screenplays/sp', img_url[2:])
                        print(f"Converted relative path to: {img_url}")
                        # If it's a local file, copy it instead of downloading
                        if os.path.exists(img_url):
                            img_filename = f"panel_{i+1}.jpg"
                            img_path = os.path.join(images_folder, img_filename)
                            import shutil
                            shutil.copy2(img_url, img_path)
                            saved_images.append({
                                'url': f"/screenplays/{comic_id}/images/{img_filename}",
                                'index': i
                            })
                            continue
                    else:
                        print(f"Skipping invalid URL: {img_url}")
                        continue
                
                print(f"Downloading image from: {img_url}")
                # Download image with timeout
                img_response = requests.get(img_url, stream=True, timeout=10)
                img_response.raise_for_status()
                
                # Save image
                img_filename = f"panel_{i+1}.jpg"
                img_path = os.path.join(images_folder, img_filename)
                
                with open(img_path, 'wb') as img_file:
                    for chunk in img_response.iter_content(chunk_size=8192):
                        img_file.write(chunk)
                
                print(f"Saved image to: {img_path}")
                saved_images.append({
                    'url': f"/screenplays/{comic_id}/images/{img_filename}",
                    'index': i
                })
                
            except Exception as img_error:
                print(f"Error saving image {i+1} from {img_url}: {str(img_error)}")
        
        if not saved_images:
            raise Exception("No images were successfully saved")
        
        # Save the original screenplay HTML
        screenplay_filename = "original_screenplay.html"
        screenplay_path = os.path.join(comic_folder, screenplay_filename)
        
        with open(screenplay_path, 'w') as f:
            f.write(screenplay_html if screenplay_html else "<html><body><h1>Screenplay not available</h1></body></html>")
        
        # Generate comic book HTML
        comic_html = generate_comic_html(saved_images, screenplay_html, comic_id)
        comic_filename = "comic.html"
        comic_path = os.path.join(comic_folder, comic_filename)
        
        with open(comic_path, 'w') as f:
            f.write(comic_html)
        
        # Return the results
        return jsonify({
            'status': 'success',
            'image_urls': [img['url'] for img in saved_images],
            'screenplay_url': f"/screenplays/{comic_id}/{screenplay_filename}",
            'comic_url': f"/screenplays/{comic_id}/{comic_filename}"
        })
        
    except Exception as inner_e:
        print(f"Error processing screenplay: {str(inner_e)}")
        import traceback
        traceback.print_exc()
        # Return error but don't fail completely
        return jsonify({
            'status': 'partial_success',
            'message': f"Comic generated but error in processing: {str(inner_e)}",
            'image_urls': [],
            'screenplay_url': None,
            'comic_url': None
        })

@app.route('/generate_story', methods=['POST'])
def generate_story():
    """Generate a story based on the user's prompt."""
    data = request.json
    prompt = data.get('prompt', '')
    
    if not prompt:
        return jsonify({
            'status': 'error',
            'message': 'Prompt cannot be empty'
        }), 400
    
    try:
        # Use the imported generate_comic_panels function
        result = generate_comic_panels(prompt)
        
        # Extract story and panels
        story = result['story']
        raw_panels = result['panels']
        
        print(f"Generated story length: {len(story)}")
        print(f"Generated panels: {len(raw_panels)}")
        
        # Sanitize the story to remove problematic characters
        sanitized_story = story.replace('\n', ' ').replace('\r', ' ').replace('\t', ' ')
        
        # Format panels for the UI
        panels = []
        for i, panel_text in enumerate(raw_panels):
            # Extract panel number and text
            panel_parts = panel_text.split(':', 1)
            if len(panel_parts) > 1:
                panel_number = panel_parts[0].strip()
                panel_text = panel_parts[1].strip()
            else:
                panel_number = f"Panel {i+1}"
                panel_text = panel_text.strip()
            
            panels.append({
                'number': panel_number,
                'text': panel_text
            })
        
        # Store in session for comic generation
        session['story'] = sanitized_story
        session['panels'] = raw_panels
        session['prompt'] = prompt
        
        # Verify session storage
        print(f"Stored in session - Story length: {len(session.get('story', ''))}")
        print(f"Stored in session - Panels count: {len(session.get('panels', []))}")
        print(f"Stored in session - Prompt: {session.get('prompt', '')}")
        
        return jsonify({
            'status': 'success',
            'story': sanitized_story,
            'panels': panels
        })
    
    except Exception as e:
        print(f"Error in generate_story: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'status': 'error',
            'message': f'Error generating story: {str(e)}'
        }), 500

@app.route('/generate_story_stream', methods=['GET'])
def generate_story_stream():
    """Stream the story generation process."""
    prompt = request.args.get('prompt', '')
    
    if not prompt:
        return jsonify({
            'status': 'error',
            'message': 'Prompt cannot be empty'
        }), 400
    
    def generate():
        try:
            # Send headers for SSE
            yield "retry: 1000\n\n"
            
            # Initialize story and panels
            story = ""
            panels = []
            
            # Stream the generation
            for result in generate_comic_panels_stream(prompt):
                story = result['story']
                raw_panels = result['panels']

                print(f"Generated panels: {result}")
                
                # Format panels for the UI
                formatted_panels = []
                for i, panel_text in enumerate(raw_panels):
                    # Extract panel number and text
                    panel_parts = panel_text.split(':', 1)
                    if len(panel_parts) > 1:
                        panel_number = panel_parts[0].strip()
                        panel_text = panel_parts[1].strip()
                    else:
                        panel_number = f"Panel {i+1}"
                        panel_text = panel_text.strip()
                    
                    formatted_panels.append({
                        'number': panel_number,
                        'text': panel_text
                    })
                
                # Send the current state
                data = json.dumps({
                    'story': story, 
                    'panels': formatted_panels, 
                    'complete': result['complete']
                })
                yield f"data: {data}\n\n"
                
                # If generation is complete, store in session
                if result['complete']:
                    session['story'] = story
                    session['panels'] = raw_panels
                    session['prompt'] = prompt
                    break
                
                # Small delay to prevent overwhelming the client
                time.sleep(0.1)
                
        except Exception as e:
            error_data = json.dumps({'status': 'error', 'message': str(e)})
            yield f"data: {error_data}\n\n"
    
    response = Response(stream_with_context(generate()), content_type='text/event-stream')
    response.headers['Cache-Control'] = 'no-cache'
    response.headers['X-Accel-Buffering'] = 'no'
    return response

@app.route('/generate_comic', methods=['POST'])
def generate_comic():
    """Generate comic images based on the story panels."""
    # Try to get story from session first
    story = session.get('story', '')
    prompt = session.get('prompt', '')
    
    # If not in session, try to get from request
    if not story:
        data = request.json
        if data:
            story = data.get('story', '')
            prompt = data.get('prompt', '')
    
    print(f"Session data - Prompt: {prompt}")
    print(f"Story length: {len(story) if story else 'None'}")
    
    if not story:
        return jsonify({
            'status': 'error',
            'message': 'No story found. Please generate a story first.'
        }), 400
    
    try:
        # Sanitize the story to remove problematic characters
        sanitized_story = story.replace('\n', ' ').replace('\r', ' ').replace('\t', ' ')
        
        # Start the comic generation process
        artwork_id = StartComicGeneration(sanitized_story, prompt)
        
        if not artwork_id:
            return jsonify({
                'status': 'error',
                'message': 'Failed to start comic generation'
            }), 500
        
        # Poll until complete or timeout
        max_attempts = 60  # 5 minutes (5 * 60 seconds / 5 second interval)
        attempts = 0
        
        while attempts < max_attempts:
            # Check the status
            result = poll_comic_generation(artwork_id)
            
            if not result:
                attempts += 1
                time.sleep(5)
                continue
                
            if result['status'] == 'complete':
                try:
                    # Generate the screenplay HTML
                    screenplay_html = get_html_screen_play(artwork_id)
                    
                    # Create a unique folder for this comic
                    comic_id = f"comic_{int(time.time())}"
                    comic_folder = os.path.join('screenplays', comic_id)
                    images_folder = os.path.join(comic_folder, 'images')
                    
                    os.makedirs(comic_folder, exist_ok=True)
                    os.makedirs(images_folder, exist_ok=True)
                    
                    # Extract image URLs from the screenplay HTML
                    image_urls = extract_image_urls(screenplay_html)
                    
                    # Download and save images
                    saved_images = []
                    for i, img_url in enumerate(image_urls):
                        try:
                            # Download image
                            img_response = requests.get(img_url, stream=True)
                            img_response.raise_for_status()
                            
                            # Save image
                            img_filename = f"panel_{i+1}.jpg"
                            img_path = os.path.join(images_folder, img_filename)
                            
                            with open(img_path, 'wb') as img_file:
                                for chunk in img_response.iter_content(chunk_size=8192):
                                    img_file.write(chunk)
                            
                            saved_images.append({
                                'url': f"/screenplays/{comic_id}/images/{img_filename}",
                                'index': i
                            })
                            
                        except Exception as img_error:
                            print(f"Error saving image {i+1}: {str(img_error)}")
                    
                    # Save the original screenplay HTML
                    screenplay_filename = "original_screenplay.html"
                    screenplay_path = os.path.join(comic_folder, screenplay_filename)
                    
                    with open(screenplay_path, 'w',encoding="utf-8") as f:
                                                                                                           f.write(screenplay_html if screenplay_html else "<html><body><h1>Screenplay not available</h1></body></html>")
                    
                    # Generate comic book HTML
                    comic_html = generate_comic_html(saved_images, screenplay_html, comic_id)
                    comic_filename = "comic.html"
                    comic_path = os.path.join(comic_folder, comic_filename)
                    
                    with open(comic_path, 'w',encoding="utf-8") as f:
                        f.write(comic_html)
                    
                    # Return the results
                    return jsonify({
                        'status': 'success',
                        'image_urls': [img['url'] for img in saved_images],
                        'screenplay_url': f"/screenplays/{comic_id}/{screenplay_filename}",
                        'comic_url': f"/screenplays/{comic_id}/{comic_filename}"
                    })
                    
                except Exception as inner_e:
                    print(f"Error processing screenplay: {str(inner_e)}")
                    import traceback
                    traceback.print_exc()
                    # Return error but don't fail completely
                    return jsonify({
                        'status': 'partial_success',
                        'message': f"Comic generated but error in processing: {str(inner_e)}",
                        'image_urls': [],
                        'screenplay_url': None,
                        'comic_url': None
                    })
            
            elif result['status'] == 'error':
                return jsonify({
                    'status': 'error',
                    'message': result.get('message', 'Unknown error during comic generation')
                }), 500
            
            # Wait before polling again
            time.sleep(5)
            attempts += 1
        
        # If we reach here, we've timed out
        return jsonify({
            'status': 'error',
            'message': 'Comic generation timed out. Please try again.'
        }), 504
    
    except Exception as e:
        print(f"Error generating comic: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({
            'status': 'error',
            'message': f'Error generating comic: {str(e)}'
        }), 500

@app.route('/screenplays/<path:filename>')
def serve_screenplay(filename):
    """Serve the screenplay HTML files."""
    return send_from_directory('screenplays', filename)

@app.route('/static/js/<path:filename>')
def serve_static_js(filename):
    """Serve static JavaScript files."""
    return send_from_directory('static/js', filename)

def extract_image_urls(html_content):
    """Extract image URLs from the HTML content."""
    import re
    from bs4 import BeautifulSoup
    
    # Try using BeautifulSoup first for more reliable extraction
    try:
        soup = BeautifulSoup(html_content, 'html.parser')
        images = soup.find_all('img')
        urls = [img.get('src') for img in images if img.get('src')]
        print(f"BeautifulSoup found {len(urls)} images")
        if urls:
            return urls
    except Exception as e:
        print(f"BeautifulSoup extraction failed: {e}, falling back to regex")
    
    # Fallback to regex if BeautifulSoup fails or finds no images
    pattern = r'<img[^>]+src="([^"]+)"'
    urls = re.findall(pattern, html_content)
    print(f"Regex found {len(urls)} images")
    return urls

def extract_dialogues(html_content):
    """Extract character dialogues from the screenplay HTML."""
    from bs4 import BeautifulSoup
    
    dialogues = []
    
    try:
        soup = BeautifulSoup(html_content, 'html.parser')
        panels = soup.find_all('div', class_='panel')
        
        for panel_index, panel in enumerate(panels):
            panel_dialogues = []
            characters = panel.find_all('div', class_='character')
            
            for character in characters:
                name_elem = character.find('strong')
                name = name_elem.text.strip() if name_elem else "Unknown"
                
                # Find dialogue text - look for text that starts with "Dialog:"
                dialogue_text = None
                for div in character.find_all('div'):
                    text = div.text.strip()
                    if 'dialog:' in text.lower():
                        dialogue_text = text.split(':', 1)[1].strip() if ':' in text else text
                        break
                
                if dialogue_text:
                    panel_dialogues.append({
                        'character': name,
                        'text': dialogue_text
                    })
            
            dialogues.append({
                'panel_index': panel_index,
                'dialogues': panel_dialogues
            })
        
        print(f"Extracted dialogues for {len(dialogues)} panels")
        for panel in dialogues:
            print(f"Panel {panel['panel_index']} has {len(panel['dialogues'])} dialogues")
        
    except Exception as e:
        print(f"Error extracting dialogues: {str(e)}")
        import traceback
        traceback.print_exc()
    
    return dialogues

def generate_comic_html(images, screenplay_html, comic_id):
    """Generate a comic book style HTML from the images and screenplay."""
    dialogues = extract_dialogues(screenplay_html)
    
    html = """<!DOCTYPE html>
<html>
<head>
    <title>Comic Book</title>
    <style>
        body {
            font-family: 'Comic Sans MS', cursive, sans-serif;
            background-color: #f5f5f5;
            margin: 0;
            padding: 20px;
        }
        .comic-container {
            max-width: 900px;
            margin: 0 auto;
            background-color: white;
            padding: 20px;
            box-shadow: 0 0 10px rgba(0,0,0,0.1);
        }
        .comic-title {
            text-align: center;
            font-size: 28px;
            margin-bottom: 20px;
            color: #333;
        }
        .panel {
            position: relative;
            background: white;
            padding: 20px;
            margin-bottom: 30px;
            border-radius: 8px;
            box-shadow: 0 2px 4px rgba(0, 0, 0, 0.1);
        }
        .panel h2 {
            color: #2c3e50;
            border-bottom: 2px solid #3498db;
            padding-bottom: 10px;
        }
        .panel-info {
            display: none; /* Hide the panel info */
        }
        .info-item {
            margin: 5px 0;
        }
        .info-label {
            font-weight: bold;
            color: #7f8c8d;
        }
        .storyline {
            display: none; /* Hide the storyline section */
        }
        .characters {
            display: none; /* Initially hide the characters section */
        }
        .character {
            margin: 15px 0;
            padding: 10px;
            background: #f8f9fa;
            border-radius: 4px;
        }
        .panel-image-container {
            position: relative;
            margin-top: 20px;
        }
        .panel-image {
            max-width: 100%;
            height: auto;
            display: block;
        }
    </style>
</head>
<body>
    <div class="comic-container">
        <h1 class="comic-title">Spider-Man Comic</h1>
"""
    
    # Create panels with the same structure as the original screenplay
    # but using the local image paths
    for i, image in enumerate(images):
        panel_index = image['index']
        panel_dialogues = next((d for d in dialogues if d['panel_index'] == panel_index), {'dialogues': []})
        
        html += f"""
        <div class="panel">
            
            <div class="panel-info">
                <!-- Panel info is preserved but hidden -->
            </div>

            <div class="storyline">
                <div class="info-label">Storyline:</div>
            </div>

            <div class="characters">
                <div class="info-label">Characters:</div>
"""
        
        # Add character information in the same format as the original screenplay
        for dialogue in panel_dialogues['dialogues']:
            html += f"""
                <div class="character">
                    <strong>{dialogue['character']}</strong>
                    <div>Dialog: {dialogue['text']}</div>
                </div>
"""
        
        html += f"""
            </div>
            <div class="panel-image-container">
                <img src="{image['url']}" alt="Panel {panel_index + 1}" class="panel-image" />
            </div>
        </div>
"""
    
    # Add script references and initialization
    html += """
    </div>
    <!-- Include TensorFlow.js -->
    <script src="https://cdn.jsdelivr.net/npm/@tensorflow/tfjs@3.11.0/dist/tf.min.js"></script>
    <script src="https://cdn.jsdelivr.net/npm/@tensorflow-models/coco-ssd@2.2.2/dist/coco-ssd.min.js"></script>
    
    <!-- Include the app.js script -->
    <script src="/static/js/app.js"></script>
    
    <script>
        // Initialize the comic bubbles when the page loads
        document.addEventListener('DOMContentLoaded', function() {
            // If the app.js initializeBubbles function exists, call it
            if (typeof initializeBubbles === 'function') {
                console.log('Calling initializeBubbles from app.js');
                initializeBubbles();
            } else {
                console.error('initializeBubbles function not found in app.js');
                // Fallback to show characters section if TensorFlow fails
                document.querySelectorAll('.characters').forEach(section => {
                    section.style.display = 'block';
                });
            }
        });
    </script>
</body>
</html>
"""
    
    return html

@app.route('/save_story_to_session', methods=['POST'])
def save_story_to_session():
    """Save the story to the session."""
    data = request.json
    
    # Store in session
    session['story'] = data.get('story', '')
    session['prompt'] = data.get('prompt', '')
    
    # Convert panels to the format expected by the backend
    raw_panels = []
    for panel in data.get('panels', []):
        panel_text = f"{panel.get('number')}: {panel.get('text')}"
        raw_panels.append(panel_text)
    
    session['panels'] = raw_panels
    
    # Verify session storage
    print(f"Saved to session - Story length: {len(session.get('story', ''))}")
    print(f"Saved to session - Panels count: {len(session.get('panels', []))}")
    print(f"Saved to session - Prompt: {session.get('prompt', '')}")
    
    return jsonify({'status': 'success'})

if __name__ == '__main__':
    # Change port from 6000 to 8000
    port = 8000
    
    print(f"Starting server on http://0.0.0.0:{port}")
    print("You can access this server from other devices using your machine's IP address")
    
    # Get and display the machine's IP address
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip_address = s.getsockname()[0]
        s.close()
        print(f"Your machine's IP address is: {ip_address}")
        print(f"Try accessing: http://{ip_address}:{port}")
    except Exception as e:
        print(f"Could not determine IP address: {e}")
    
    # Run the app with debug enabled and on all interfaces
    app.run(debug=True, host='0.0.0.0', port=port)