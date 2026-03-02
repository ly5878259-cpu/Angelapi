from flask import Flask, request, jsonify
from flask_cors import CORS
import asyncio
import aiohttp
import logging
from concurrent.futures import ThreadPoolExecutor
import time
import json
from urllib.parse import quote
import os
import threading
import re
from datetime import datetime, timedelta
from collections import defaultdict
import hashlib
import pickle

# ============ FLASK APP (API) ============
app = Flask(__name__)
CORS(app)
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ============ CACHE SYSTEM ============
class CacheSystem:
    def __init__(self, ttl=1800):  # 30 minutes TTL by default
        self.cache = {}
        self.ttl = ttl
        self.lock = threading.Lock()
        
    def _get_key(self, url):
        """Generate cache key from URL"""
        return hashlib.md5(url.encode()).hexdigest()
    
    def get(self, url):
        """Get cached result for URL"""
        with self.lock:
            key = self._get_key(url)
            if key in self.cache:
                entry = self.cache[key]
                if time.time() - entry['timestamp'] < self.ttl:
                    logger.info(f"💾 CACHE HIT: {url[:50]}...")
                    return entry['result']
                else:
                    # Cache expired
                    del self.cache[key]
        return None
    
    def set(self, url, result):
        """Cache result for URL"""
        with self.lock:
            key = self._get_key(url)
            self.cache[key] = {
                'result': result,
                'timestamp': time.time(),
                'url': url
            }
            logger.info(f"💾 CACHE SET: {url[:50]}...")
    
    def clear_expired(self):
        """Clear expired cache entries"""
        with self.lock:
            now = time.time()
            expired_keys = []
            for key, entry in self.cache.items():
                if now - entry['timestamp'] > self.ttl:
                    expired_keys.append(key)
            
            for key in expired_keys:
                del self.cache[key]
            
            if expired_keys:
                logger.info(f"🧹 Cleared {len(expired_keys)} expired cache entries")
    
    def stats(self):
        """Get cache statistics"""
        with self.lock:
            now = time.time()
            total = len(self.cache)
            active = sum(1 for entry in self.cache.values() 
                        if now - entry['timestamp'] < self.ttl)
            return {
                'total': total,
                'active': active,
                'size_mb': len(pickle.dumps(self.cache)) / (1024 * 1024)
            }

# Initialize cache (30 minutes TTL)
cache = CacheSystem(ttl=1800)

# ============ RATE LIMITING (Par URL) ============
url_request_timestamps = defaultdict(list)
url_request_lock = threading.Lock()

def check_url_rate_limit(url):
    """Check if URL has exceeded rate limit (max 3 requests in 15 seconds)"""
    with url_request_lock:
        current_time = time.time()
        
        # Remove old timestamps (older than 15 seconds)
        url_request_timestamps[url] = [t for t in url_request_timestamps[url] 
                                      if current_time - t < 15]
        
        # Check if URL has been requested 3 times in last 15 seconds
        if len(url_request_timestamps[url]) >= 3:
            return False
        
        # Add current timestamp
        url_request_timestamps[url].append(current_time)
        return True

def get_url_wait_time(url):
    """Get remaining wait time for a URL"""
    with url_request_lock:
        if url in url_request_timestamps and url_request_timestamps[url]:
            # Keep only timestamps from last 15 seconds
            current_time = time.time()
            recent_timestamps = [t for t in url_request_timestamps[url] 
                                if current_time - t < 15]
            
            if len(recent_timestamps) >= 3:
                # Get the oldest of the 3 recent requests
                oldest_request = min(recent_timestamps)
                elapsed = current_time - oldest_request
                return max(0, 15 - elapsed)
    return 0

def get_client_ip():
    """Get real client IP address"""
    if request.headers.get('X-Forwarded-For'):
        ip = request.headers.get('X-Forwarded-For').split(',')[0].strip()
    elif request.headers.get('X-Real-IP'):
        ip = request.headers.get('X-Real-IP')
    else:
        ip = request.remote_addr
    return ip

# ============ CONFIGURATION ============
ENGINES = [
    # API primaire (essayée en premier)
    {
        'url': 'https://bypassap-amber.vercel.app/api/Bypass?url={url}',
        'name': 'bypassap',
        'primary': True
    },
    {
        'url': 'https://free.baconbypass.online/bypass?url={url}',
        'name': 'bacon-free'
    },
    {
        'url': 'https://www.ace-bypass.com/api/bypass?url={url}&apikey=FREE_g32SpH7zYjG3pWhc0CYx3g',
        'name': 'ace-bypass',
        'condition': lambda url: 'linkvertise.com' in url
    },
    {
        'url': 'https://private-api-beta.vercel.app/api/Bypass?url={url}',
        'name': 'private-api-beta'
    },
    {
        'url': 'https://nigger-jet.vercel.app/bypass?url={url}',
        'name': 'jet'
    },
    {
        'url': 'https://rtao.lol/free/v2/bypass?url={url}',
        'name': 'rtao'
    },
    {
        'url': 'https://trw.lat/api/bypass?apikey=TRW_FREE-GAY-15a92945-9b04-4c75-8337-f2a6007281e9&url={url}',
        'name': 'trw'
    },
    {
        'url': 'https://camper-lol2.vercel.app/api/bypass?key=041205&url={url}',
        'name': 'camper-lol2'
    },
    {
        'url': 'https://rtao-warutchamchoy-web.vercel.app/userscript/bypass?url={url}',
        'name': 'rtao-warutchamchoy'
    },
    {
        'url': 'https://bypassap-amber.vercel.app/api/linkvertise?url={url}',
        'name': 'bypassap-linkvertise',
        'condition': lambda url: 'linkvertise.com' in url
    }
]

ERROR_KEYWORDS = [
    'already', 'being', 'failed', 'error', 'limit', 'wait', 'try again',
    'rate limit', 'too many', 'busy', 'queue', 'processing', 'unsupported',
    'not supported', 'unsupported_url', 'invalid', 'cannot', 'unable',
    'not found', 'not available', 'denied', 'rejected', 'blocked',
    'bypass failed', 'failed to bypass', 'error processing'
]

PROMO_PATTERNS = [
    'dsc.gg', 'discord.gg', 'discord.com/invite', 'join our',
    'join discord', 'support server', 'discord server', 'free access',
    'promo', 'advertise', 'sponsor', 'donate', 'support us', 'join us'
]

# Cache statistics
cache_stats = {
    'total_requests': 0,
    'cache_hits': 0,
    'cache_misses': 0
}

# ============ BYPASS API CLASS ============
class BypassAPI:
    def __init__(self):
        self.session = None
        self.timeout = aiohttp.ClientTimeout(total=120)  # 2 minutes par engine
        self.global_timeout = 180  # 3 minutes max total
        self.max_retries = 1  # 1 retry seulement
        
    async def __aenter__(self):
        self.session = aiohttp.ClientSession(timeout=self.timeout)
        return self
        
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.session:
            await self.session.close()
    
    def is_valid_result(self, text: str) -> bool:
        """Check if result is valid (accepts URLs, keys, and other valid responses)"""
        if not text or not isinstance(text, str):
            return False
        
        text_lower = text.lower()
        
        # Check for error keywords
        for keyword in ERROR_KEYWORDS:
            if keyword in text_lower:
                return False
        
        # Check for promotion
        for pattern in PROMO_PATTERNS:
            if pattern in text_lower:
                return False
        
        # Check if it's just the word "success" (invalid)
        if text_lower.strip() == 'success':
            return False
        
        # Reject if it's just a number (like "0.37", "1.23", etc.)
        try:
            # Try to convert to float
            float(text)
            # If successful and it's a simple number, reject it
            # But allow numbers that are part of longer strings (like in URLs)
            if re.match(r'^\d+(\.\d+)?$', text.strip()):
                return False
        except ValueError:
            pass
        
        # Accept URLs (http:// or https://)
        if text.startswith('http://') or text.startswith('https://'):
            return True
        
        # Accept keys like FREE_... (32 hex chars after FREE_)
        if text.startswith('FREE_') and len(text) > 36:
            # Check if it's a valid FREE_ key format
            key_part = text[5:]  # Remove "FREE_"
            if len(key_part) == 32 and all(c in '0123456789abcdef' for c in key_part.lower()):
                return True
        
        # Accept other API keys/tokens that are reasonably long
        if len(text.strip()) >= 20 and ' ' not in text:
            # Check if it looks like a token/key
            if any(c.isalpha() for c in text) and any(c.isdigit() for c in text):
                return True
        
        return False
    
    def extract_result(self, data, engine_name: str = None) -> str:
        """Extract result from API response"""
        try:
            if isinstance(data, str):
                data = data.strip()
                if self.is_valid_result(data):
                    return data
                return None
            
            elif isinstance(data, dict):
                # Traitement spécial pour bypassap (API primaire)
                if engine_name == 'bypassap':
                    # Format: {"success":true,"time_taken":"0.68","data":{"success":true,"result":"..."}}
                    if isinstance(data, dict) and data.get('success'):
                        if 'data' in data and isinstance(data['data'], dict):
                            if data['data'].get('success'):
                                result = data['data'].get('result')
                                if result and self.is_valid_result(str(result)):
                                    return str(result)
                
                # Traitement spécial pour bypassap-linkvertise
                elif engine_name == 'bypassap-linkvertise':
                    # Format: {"success":true,"time_taken":"7.26","data":{"success":true,"result":{"data":"..."}}}
                    if isinstance(data, dict) and data.get('success'):
                        if 'data' in data and isinstance(data['data'], dict):
                            if data['data'].get('success'):
                                result_data = data['data'].get('result')
                                if isinstance(result_data, dict) and 'data' in result_data:
                                    result = result_data['data']
                                    if result and self.is_valid_result(str(result)):
                                        return str(result)
                
                # Traitement spécial pour camper-lol2
                elif engine_name == 'camper-lol2':
                    if isinstance(data, dict) and data.get('success'):
                        result = data.get('result')
                        if result and self.is_valid_result(str(result)):
                            return str(result)
                
                # Traitement spécial pour rtao-warutchamchoy
                elif engine_name == 'rtao-warutchamchoy':
                    # Format: {"status":"success","result":"...","time_taken":"..."}
                    if isinstance(data, dict) and data.get('status') == 'success':
                        result = data.get('result')
                        if result and self.is_valid_result(str(result)):
                            return str(result)
                
                # Recherche générique dans les clés prioritaires
                priority_keys = ['result', 'url', 'link', 'direct_link', 
                               'download_url', 'bypassed_url', 'data', 'response']
                
                for key in priority_keys:
                    if key in data:
                        result = self.extract_result(data[key], engine_name)
                        if result:
                            return result
                
                # Recherche dans toutes les valeurs
                for key, value in data.items():
                    if key not in ['success', 'status', 'time', 'time_taken', 'message', 'x_user_id']:
                        result = self.extract_result(value, engine_name)
                        if result:
                            return result
            
            elif isinstance(data, list):
                for item in data:
                    result = self.extract_result(item, engine_name)
                    if result:
                        return result
            
            return None
        except Exception as e:
            logger.debug(f"Error extracting result: {e}")
            return None
    
    async def test_engine(self, engine: dict, target_url: str) -> str:
        """Test an engine and return result if valid"""
        try:
            # Check engine condition
            if 'condition' in engine and not engine['condition'](target_url):
                return None
            
            engine_url = engine['url']
            engine_name = engine['name']
            
            encoded_url = quote(target_url, safe='')
            
            if '{url}' in engine_url:
                request_url = engine_url.format(url=encoded_url)
            else:
                request_url = engine_url + encoded_url
            
            logger.debug(f"Testing engine: {engine_name}")
            
            async with self.session.get(request_url) as response:
                if response.status == 200:
                    content_type = response.headers.get('Content-Type', '')
                    
                    # Try JSON first
                    if 'application/json' in content_type:
                        try:
                            data = await response.json()
                            result = self.extract_result(data, engine_name)
                            
                            if result and self.is_valid_result(result):
                                logger.debug(f"✓ Engine {engine_name} succeeded (JSON)")
                                return result
                        except json.JSONDecodeError:
                            pass
                    
                    # Try text
                    text = await response.text()
                    text = text.strip()
                    
                    # Remove any surrounding quotes
                    if text.startswith('"') and text.endswith('"'):
                        text = text[1:-1]
                    
                    if self.is_valid_result(text):
                        logger.debug(f"✓ Engine {engine_name} succeeded (text)")
                        return text
                
                return None
                
        except asyncio.TimeoutError:
            logger.debug(f"✗ Engine {engine_name} timeout (120s)")
            return None
        except Exception as e:
            logger.debug(f"✗ Engine {engine_name} error: {e}")
            return None
    
    async def try_all_engines_parallel(self, url: str) -> str:
        """Try all engines in parallel"""
        tasks = []
        primary_engine = None
        
        # Separate primary engine
        for engine in ENGINES:
            if engine.get('primary', False):
                primary_engine = engine
            else:
                tasks.append(self.test_engine(engine, url))
        
        # Try primary engine first (blocking)
        primary_result = None
        if primary_engine:
            primary_result = await self.test_engine(primary_engine, url)
        
        if primary_result:
            return primary_result
        
        # If primary failed, try others in parallel
        if tasks:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            
            for result in results:
                if isinstance(result, str) and self.is_valid_result(result):
                    return result
        
        return None
    
    async def bypass_with_retry(self, url: str) -> dict:
        """Try bypass with automatic retry"""
        if not url or not url.startswith(('http://', 'https://')):
            return {'success': False, 'error': 'Invalid URL'}
        
        # Check cache first
        cached_result = cache.get(url)
        if cached_result:
            cache_stats['cache_hits'] += 1
            return {'success': True, 'result': cached_result, 'cached': True}
        
        cache_stats['cache_misses'] += 1
        
        for attempt in range(self.max_retries + 1):
            try:
                result = await asyncio.wait_for(
                    self.try_all_engines_parallel(url),
                    timeout=self.global_timeout
                )
                
                if result:
                    # Cache the successful result
                    cache.set(url, result)
                    return {'success': True, 'result': result, 'cached': False}
                
                if attempt < self.max_retries:
                    wait_time = 5 * (attempt + 1)  # Wait 5, 10 seconds between retries
                    await asyncio.sleep(wait_time)
                    
            except asyncio.TimeoutError:
                if attempt == self.max_retries:
                    return {'success': False, 'error': 'Timeout after all retries (3 minutes)'}
            except Exception as e:
                logger.error(f"Bypass error: {e}")
                if attempt == self.max_retries:
                    return {'success': False, 'error': 'Internal error'}
        
        return {'success': False, 'error': 'All engines failed after retries'}

def run_async(coro):
    """Run async function in sync context"""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()

# ============ FLASK ROUTES ============
@app.route('/bypass', methods=['GET'])
def bypass():
    """Main bypass endpoint with rate limiting and cache"""
    # Get client IP
    client_ip = get_client_ip()
    
    # Update total requests
    cache_stats['total_requests'] += 1
    
    # Log the request with IP
    url = request.args.get('url', '')
    user_agent = request.headers.get('User-Agent', 'Unknown')
    referer = request.headers.get('Referer', 'Direct')
    
    logger.info(f"🌐 REQUEST FROM: {client_ip}")
    logger.info(f"   URL: {url[:100]}...")
    logger.info(f"   User-Agent: {user_agent[:50]}...")
    logger.info(f"   Referer: {referer}")
    logger.info(f"   Timestamp: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    logger.info("   " + "-" * 50)
    
    if not url:
        return jsonify({'success': False, 'error': 'URL parameter is required'}), 400
    
    # Check cache first (cache hits don't count toward rate limit)
    cached_result = cache.get(url)
    if cached_result:
        cache_stats['cache_hits'] += 1
        logger.info(f"💾 CACHE HIT: {client_ip} for {url[:50]}...")
        return jsonify({'success': True, 'result': cached_result, 'cached': True})
    
    # Check rate limit for this URL (only for cache misses)
    if not check_url_rate_limit(url):
        wait_time = get_url_wait_time(url)
        logger.warning(f"⛔ URL RATE LIMIT EXCEEDED: {url} by {client_ip}")
        logger.warning(f"   Must wait: {wait_time:.1f} seconds")
        return jsonify({
            'success': False, 
            'error': f'Rate limit exceeded for this URL. Please wait {wait_time:.1f} seconds.'
        }), 429
    
    try:
        async def process():
            async with BypassAPI() as api:
                return await api.bypass_with_retry(url)
        
        result = run_async(process())
        
        # Log result
        if result.get('success'):
            logger.info(f"✅ SUCCESS: {client_ip}")
            logger.info(f"   Result: {result['result'][:100]}...")
        else:
            logger.info(f"❌ FAILED: {client_ip}")
            logger.info(f"   Error: {result.get('error', 'Unknown error')}")
        
        return jsonify(result)
            
    except Exception as e:
        logger.error(f"🔥 ERROR: {client_ip} - {str(e)}")
        return jsonify({'success': False, 'error': 'Internal server error'}), 500

@app.route('/health', methods=['GET'])
def health():
    """Health check endpoint"""
    client_ip = get_client_ip()
    logger.info(f"📊 HEALTH CHECK: {client_ip}")
    
    cache_stats_data = cache.stats()
    
    return jsonify({
        'status': 'healthy',
        'timestamp': time.strftime('%Y-%m-%d %H:%M:%S'),
        'engines': len(ENGINES),
        'primary_engine': 'bypassap',
        'retries': 1,
        'engine_timeout_seconds': 120,
        'global_timeout_seconds': 180,
        'rate_limit': '3 requests per 15 seconds per URL (cache hits dont count)',
        'cache_stats': {
            'total_requests': cache_stats['total_requests'],
            'cache_hits': cache_stats['cache_hits'],
            'cache_misses': cache_stats['cache_misses'],
            'hit_ratio': f"{(cache_stats['cache_hits'] / cache_stats['total_requests'] * 100):.1f}%" if cache_stats['total_requests'] > 0 else "0%",
            'active_entries': cache_stats_data['active'],
            'total_entries': cache_stats_data['total']
        },
        'cache_ttl_minutes': 30,
        'version': '8.2.7'
    })

@app.route('/cache/clear', methods=['POST'])
def clear_cache():
    """Clear cache endpoint (admin only)"""
    client_ip = get_client_ip()
    logger.info(f"🗑️ CACHE CLEAR REQUEST: {client_ip}")
    
    # Simple authentication (can be improved)
    auth_token = request.headers.get('X-Auth-Token')
    if auth_token != os.getenv('ADMIN_TOKEN', 'admin123'):
        return jsonify({'success': False, 'error': 'Unauthorized'}), 401
    
    # Clear cache
    old_stats = cache.stats()
    cache.cache.clear()
    
    logger.info(f"🗑️ Cache cleared. Was {old_stats['active']} active entries")
    
    return jsonify({
        'success': True,
        'message': f"Cache cleared. Removed {old_stats['active']} entries.",
        'cleared_at': time.strftime('%Y-%m-%d %H:%M:%S')
    })

@app.route('/supported', methods=['GET'])
def supported():
    """List supported services"""
    client_ip = get_client_ip()
    logger.info(f"📋 SUPPORTED LIST: {client_ip}")
    
    services = [
        "linkvertise.com", "adfoc.us", "direct-link.net", "link-hub.net",
        "link-to.net", "link-center.net", "ouo.io", "ouo.press", "work.link",
        "bc.vc", "adfly.com", "bit.ly", "tinyurl.com", "cutt.ly", "is.gd"
    ]
    
    return jsonify({
        'success': True,
        'services': services,
        'count': len(services),
        'note': 'ACE bypass and bypassap-linkvertise are only used for Linkvertise links'
    })

@app.errorhandler(404)
def not_found(e):
    """Return 404 for all undefined routes"""
    return jsonify({
        'success': False,
        'error': 'Endpoint not found. Available endpoints: /bypass, /health, /supported, /cache/clear'
    }), 404

# ============ MAINTENANCE THREAD ============
def maintenance_worker():
    """Background thread for cache maintenance"""
    while True:
        try:
            # Clear expired cache entries
            cache.clear_expired()
            
            # Log cache stats every hour
            stats = cache.stats()
            logger.info(f"📊 Cache Stats: {stats['active']}/{stats['total']} active entries, "
                       f"{cache_stats['cache_hits']}/{cache_stats['total_requests']} hits "
                       f"({(cache_stats['cache_hits']/cache_stats['total_requests']*100 if cache_stats['total_requests'] > 0 else 0):.1f}% hit rate)")
            
            time.sleep(3600)  # Run every hour
            
        except Exception as e:
            logger.error(f"Maintenance worker error: {str(e)}")
            time.sleep(60)

# ============ START EVERYTHING ============
def start_flask():
    app.run(host='0.0.0.0', port=3000, debug=False, use_reloader=False)

if __name__ == '__main__':
    logger.info("=" * 60)
    logger.info("🚀 Starting Bypass API v8.2.7")
    logger.info("=" * 60)
    logger.info("📊 Features:")
    logger.info("   • API-only (no web interface)")
    logger.info("   • Primary engine: bypassap (tried first)")
    logger.info("   • 10 bypass engines total")
    logger.info("   • Rate limiting: 3 requests per URL per 15 seconds")
    logger.info("   • Cache hits don't count toward rate limit")
    logger.info("   • Cache system with 30 minute TTL")
    logger.info("   • Auto-retry up to 1 time")
    logger.info("   • Engine timeout: 120 seconds (2 minutes)")
    logger.info("   • Global timeout: 180 seconds (3 minutes)")
    logger.info("   • Rejects simple numbers like '0.37' as invalid results")
    logger.info("   • Accepts URLs and API keys as valid results")
    logger.info("=" * 60)
    
    # Start maintenance thread
    maintenance_thread = threading.Thread(target=maintenance_worker, daemon=True)
    maintenance_thread.start()
    
    logger.info("✅ API is running!")
    logger.info("   • API: http://localhost:3000/bypass?url=...")
    logger.info("   • Cache: 30 minute TTL, automatic cleanup")
    logger.info("   • Rate limit: 3 requests per 15 seconds per URL")
    logger.info("   • Primary engine: bypassap")
    logger.info("   • Engine timeout: 2 minutes")
    logger.info("   • Global timeout: 3 minutes")
    logger.info("=" * 60)
    
    # Start Flask
    try:
        start_flask()
    except KeyboardInterrupt:
        logger.info("=" * 60)
        logger.info("👋 Shutting down...")
        logger.info(f"📊 Final Cache Stats: {cache.stats()}")
        logger.info("=" * 60)