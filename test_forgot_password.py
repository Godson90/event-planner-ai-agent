#!/usr/bin/env python3
"""
Test script to verify the /api/forgot-password endpoint responds quickly
even when SMTP is misconfigured or slow.
"""

import time
import requests

def test_forgot_password_response_time():
    """Test that the forgot-password endpoint responds within 2 seconds."""
    url = "http://127.0.0.1:5000/api/forgot-password"
    email = "test@example.com"
    
    print("Testing /api/forgot-password endpoint...")
    print(f"URL: {url}")
    print(f"Email: {email}")
    print()
    
    start_time = time.time()
    
    try:
        response = requests.post(
            url,
            json={"email": email},
            headers={"Content-Type": "application/json"},
            timeout=5  # 5 second timeout for the test itself
        )
        
        end_time = time.time()
        response_time = end_time - start_time
        
        print(f"✓ Response received in {response_time:.2f} seconds")
        print(f"  Status Code: {response.status_code}")
        print(f"  Response: {response.json()}")
        print()
        
        if response_time < 2.0:
            print("✓ PASS: Response time is acceptable (< 2 seconds)")
            return True
        else:
            print(f"✗ FAIL: Response time too slow ({response_time:.2f}s >= 2s)")
            print("  This suggests the endpoint may still be blocking on email send")
            return False
            
    except requests.exceptions.Timeout:
        print("✗ FAIL: Request timed out after 5 seconds")
        print("  The endpoint is still hanging")
        return False
        
    except requests.exceptions.ConnectionError as e:
        print(f"✗ ERROR: Could not connect to server: {e}")
        print("  Make sure Flask is running on http://127.0.0.1:5000")
        return False
        
    except Exception as e:
        print(f"✗ ERROR: Unexpected error: {e}")
        return False

if __name__ == "__main__":
    print("=" * 60)
    print("Forgot Password Endpoint Response Time Test")
    print("=" * 60)
    print()
    
    success = test_forgot_password_response_time()
    
    print()
    print("=" * 60)
    if success:
        print("TEST PASSED ✓")
        print("The endpoint responds quickly even if email sending is slow.")
    else:
        print("TEST FAILED ✗")
        print("The endpoint may still be blocking on email send.")
    print("=" * 60)
    
    exit(0 if success else 1)
