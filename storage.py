"""
Storage module - handles state persistence and file saving.
Enables resume capability by tracking downloaded URLs.
"""

import json
import hashlib
import os
from pathlib import Path
from urllib.parse import urlparse, unquote
from datetime import datetime
from typing import Set, Optional


class CrawlerState:
    """Manages crawler state for resume capability."""
    
    def __init__(self, state_file: Path):
        self.state_file = state_file
        self.downloaded: Set[str] = set()
        self.failed: Set[str] = set()
        self.queue: list[str] = []
        self.base_url: Optional[str] = None
        self.started_at: Optional[str] = None
        self._load()
    
    def _load(self):
        """Load state from disk if exists."""
        if self.state_file.exists():
            try:
                with open(self.state_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self.downloaded = set(data.get('downloaded', []))
                self.failed = set(data.get('failed', []))
                self.queue = data.get('queue', [])
                self.base_url = data.get('base_url')
                self.started_at = data.get('started_at')
            except (json.JSONDecodeError, IOError):
                pass  # Start fresh if state file is corrupted
    
    def save(self):
        """Persist state to disk."""
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        data = {
            'downloaded': list(self.downloaded),
            'failed': list(self.failed),
            'queue': self.queue,
            'base_url': self.base_url,
            'started_at': self.started_at,
            'last_updated': datetime.now().isoformat()
        }
        # Write atomically
        tmp_file = self.state_file.with_suffix('.tmp')
        with open(tmp_file, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
        tmp_file.replace(self.state_file)
    
    def mark_downloaded(self, url: str):
        """Mark URL as successfully downloaded."""
        self.downloaded.add(url)
        self.failed.discard(url)
    
    def mark_failed(self, url: str):
        """Mark URL as failed."""
        self.failed.add(url)
    
    def is_downloaded(self, url: str) -> bool:
        """Check if URL was already downloaded."""
        return url in self.downloaded
    
    def add_to_queue(self, urls: list[str]):
        """Add URLs to queue, avoiding duplicates."""
        existing = set(self.queue) | self.downloaded | self.failed
        for url in urls:
            if url not in existing:
                self.queue.append(url)
                existing.add(url)
    
    def get_next_url(self) -> Optional[str]:
        """Get next URL from queue."""
        while self.queue:
            url = self.queue.pop(0)
            if url not in self.downloaded:
                return url
        return None
    
    def get_stats(self) -> dict:
        """Get current crawl statistics."""
        return {
            'downloaded': len(self.downloaded),
            'failed': len(self.failed),
            'queued': len(self.queue),
            'total_seen': len(self.downloaded) + len(self.failed) + len(self.queue)
        }


class PageStorage:
    """Handles saving downloaded pages to disk."""
    
    # Known CDN domains that should be stored separately
    CDN_DOMAINS = {
        'cdn.jsdelivr.net',
        'cdnjs.cloudflare.com',
        'unpkg.com',
        'cdn.bootcdn.net',
        'ajax.googleapis.com',
        'fonts.googleapis.com',
        'fonts.gstatic.com',
    }
    
    def __init__(self, output_dir: Path, base_domain: str = None):
        self.output_dir = output_dir
        self.base_domain = base_domain
        self.output_dir.mkdir(parents=True, exist_ok=True)
    
    def url_to_filepath(self, url: str) -> Path:
        """Convert URL to a local filepath preserving structure."""
        parsed = urlparse(url)
        domain = parsed.netloc
        
        # Check if this is a CDN URL
        is_cdn = domain in self.CDN_DOMAINS
        
        # Start with the path
        path = unquote(parsed.path).strip('/')
        
        # For CDN URLs, prefix with _cdn/domain
        if is_cdn:
            path = f"_cdn/{domain}/{path}"
        
        # Handle empty path (homepage)
        if not path:
            path = 'index'
        
        # Handle paths ending with / (directory-style URLs)
        if path.endswith('/') or '.' not in path.split('/')[-1]:
            path = path.rstrip('/') + '/index'
        
        # Add .html extension if no extension
        if '.' not in path.split('/')[-1]:
            path += '.html'
        
        # Handle query strings by adding hash
        if parsed.query:
            query_hash = hashlib.md5(parsed.query.encode()).hexdigest()[:8]
            base, ext = os.path.splitext(path)
            path = f"{base}_{query_hash}{ext}"
        
        # Sanitize path components
        parts = path.split('/')
        sanitized = []
        for part in parts:
            # Replace problematic characters
            clean = "".join(c if c.isalnum() or c in '.-_' else '_' for c in part)
            if clean:
                sanitized.append(clean)
        
        return self.output_dir / '/'.join(sanitized)
    
    def save_page(self, url: str, content: str, content_type: str = 'text/html') -> Path:
        """Save page content to disk."""
        filepath = self.url_to_filepath(url)
        filepath.parent.mkdir(parents=True, exist_ok=True)
        
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(content)
        
        return filepath
    
    def save_binary(self, url: str, content: bytes) -> Path:
        """Save binary content (images, etc.) to disk."""
        filepath = self.url_to_filepath(url)
        filepath.parent.mkdir(parents=True, exist_ok=True)
        
        with open(filepath, 'wb') as f:
            f.write(content)
        
        return filepath
    
    def read_page(self, filepath: Path) -> Optional[str]:
        """Read a saved page from disk."""
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                return f.read()
        except (IOError, UnicodeDecodeError):
            return None

