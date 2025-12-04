"""
Downloader module - handles HTTP requests with rate limiting and robots.txt compliance.
Implements well-behaved crawler practices.
"""

import time
import logging
from urllib.parse import urlparse, urljoin
from urllib.robotparser import RobotFileParser
from typing import Optional, Tuple
from dataclasses import dataclass

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)


@dataclass
class DownloadResult:
    """Result of a download attempt."""
    url: str
    success: bool
    content: Optional[str] = None
    content_type: str = ''
    status_code: int = 0
    error: Optional[str] = None
    is_html: bool = False


class RateLimiter:
    """Simple rate limiter to be polite to servers."""
    
    def __init__(self, delay: float = 1.0):
        self.delay = delay
        self.last_request: dict[str, float] = {}
    
    def wait(self, domain: str):
        """Wait if needed before making request to domain."""
        now = time.time()
        if domain in self.last_request:
            elapsed = now - self.last_request[domain]
            if elapsed < self.delay:
                sleep_time = self.delay - elapsed
                logger.debug(f"Rate limiting: sleeping {sleep_time:.2f}s for {domain}")
                time.sleep(sleep_time)
        self.last_request[domain] = time.time()


class RobotsChecker:
    """Checks robots.txt compliance."""
    
    def __init__(self, user_agent: str):
        self.user_agent = user_agent
        self.parsers: dict[str, RobotFileParser] = {}
        self.checked_hosts: set[str] = set()
    
    def _get_robots_url(self, url: str) -> str:
        """Get robots.txt URL for a given URL."""
        parsed = urlparse(url)
        return f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    
    def _load_robots(self, url: str, session: requests.Session) -> RobotFileParser:
        """Load and parse robots.txt for a domain."""
        parsed = urlparse(url)
        host = parsed.netloc
        
        if host in self.parsers:
            return self.parsers[host]
        
        robots_url = self._get_robots_url(url)
        parser = RobotFileParser()
        
        try:
            response = session.get(robots_url, timeout=10)
            if response.status_code == 200:
                parser.parse(response.text.splitlines())
                logger.info(f"Loaded robots.txt from {robots_url}")
            else:
                # No robots.txt or error - allow all
                parser.parse([])
                logger.debug(f"No robots.txt at {robots_url} (status {response.status_code})")
        except Exception as e:
            # On error, be permissive
            parser.parse([])
            logger.warning(f"Could not fetch robots.txt: {e}")
        
        self.parsers[host] = parser
        self.checked_hosts.add(host)
        return parser
    
    def can_fetch(self, url: str, session: requests.Session) -> bool:
        """Check if URL can be fetched according to robots.txt."""
        parser = self._load_robots(url, session)
        return parser.can_fetch(self.user_agent, url)
    
    def get_crawl_delay(self, url: str) -> Optional[float]:
        """Get crawl delay from robots.txt if specified."""
        parsed = urlparse(url)
        host = parsed.netloc
        
        if host in self.parsers:
            delay = self.parsers[host].crawl_delay(self.user_agent)
            return delay
        return None


class Downloader:
    """Handles downloading pages with rate limiting and robots.txt compliance."""
    
    DEFAULT_USER_AGENT = "DocCrawler/1.0 (Documentation Archiver; +https://github.com/user/crawler)"
    
    def __init__(
        self,
        rate_limit: float = 1.0,
        timeout: int = 30,
        max_retries: int = 3,
        user_agent: Optional[str] = None,
        respect_robots: bool = True
    ):
        self.timeout = timeout
        self.user_agent = user_agent or self.DEFAULT_USER_AGENT
        self.respect_robots = respect_robots
        
        # Setup session with retries
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': self.user_agent,
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5',
            'Accept-Encoding': 'gzip, deflate',
            'Connection': 'keep-alive',
        })
        
        # Configure retries
        retry_strategy = Retry(
            total=max_retries,
            backoff_factor=1,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET", "HEAD"]
        )
        adapter = HTTPAdapter(max_retries=retry_strategy)
        self.session.mount("http://", adapter)
        self.session.mount("https://", adapter)
        
        # Rate limiter
        self.rate_limiter = RateLimiter(delay=rate_limit)
        
        # Robots.txt checker
        self.robots_checker = RobotsChecker(self.user_agent)
    
    def download(self, url: str, skip_robots: bool = False) -> DownloadResult:
        """Download a URL with all the polite crawler behaviors."""
        parsed = urlparse(url)
        domain = parsed.netloc
        
        # Check robots.txt (skip for assets if requested)
        if self.respect_robots and not skip_robots:
            if not self.robots_checker.can_fetch(url, self.session):
                logger.info(f"Blocked by robots.txt: {url}")
                return DownloadResult(
                    url=url,
                    success=False,
                    error="Blocked by robots.txt"
                )
            
            # Use crawl-delay from robots.txt if specified
            crawl_delay = self.robots_checker.get_crawl_delay(url)
            if crawl_delay:
                self.rate_limiter.delay = max(self.rate_limiter.delay, crawl_delay)
        
        # Rate limit
        self.rate_limiter.wait(domain)
        
        try:
            response = self.session.get(url, timeout=self.timeout, allow_redirects=True)
            
            content_type = response.headers.get('Content-Type', '').lower()
            is_html = 'text/html' in content_type or 'application/xhtml' in content_type
            
            if response.status_code == 200:
                return DownloadResult(
                    url=response.url,  # Use final URL after redirects
                    success=True,
                    content=response.text,
                    content_type=content_type,
                    status_code=response.status_code,
                    is_html=is_html
                )
            else:
                return DownloadResult(
                    url=url,
                    success=False,
                    status_code=response.status_code,
                    error=f"HTTP {response.status_code}"
                )
                
        except requests.exceptions.Timeout:
            logger.warning(f"Timeout downloading {url}")
            return DownloadResult(url=url, success=False, error="Timeout")
        
        except requests.exceptions.TooManyRedirects:
            logger.warning(f"Too many redirects for {url}")
            return DownloadResult(url=url, success=False, error="Too many redirects")
        
        except requests.exceptions.RequestException as e:
            logger.warning(f"Error downloading {url}: {e}")
            return DownloadResult(url=url, success=False, error=str(e))
    
    def download_binary(self, url: str) -> Optional[bytes]:
        """Download binary content (images, fonts, etc.)."""
        parsed = urlparse(url)
        domain = parsed.netloc
        
        # Rate limit
        self.rate_limiter.wait(domain)
        
        try:
            response = self.session.get(url, timeout=self.timeout, allow_redirects=True)
            if response.status_code == 200:
                return response.content
        except Exception as e:
            logger.debug(f"Error downloading binary {url}: {e}")
        
        return None
    
    def close(self):
        """Close the session."""
        self.session.close()

