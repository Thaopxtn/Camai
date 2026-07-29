import { test, expect } from '@playwright/test';

test.describe('Authentication Flow', () => {
  test('should display login screen when unauthenticated', async ({ page }) => {
    page.on('console', msg => console.log('BROWSER CONSOLE:', msg.text()));
    page.on('pageerror', err => console.log('BROWSER ERROR:', err.message));
    page.on('requestfailed', req => console.log('FAILED REQUEST:', req.url(), req.failure()?.errorText));

    // Navigate to the root, Nginx redirects to /live
    await page.goto('/');
    
    // Expect the login screen to be visible
    await expect(page.locator('text=Đăng nhập hệ thống')).toBeVisible();
    await expect(page.locator('input[type="email"]')).toBeVisible();
    await expect(page.locator('input[type="password"]')).toBeVisible();
  });

  test('should show error with invalid credentials', async ({ page }) => {
    await page.goto('/');
    
    await page.fill('input[type="email"]', 'wrong@camai.vn');
    await page.fill('input[type="password"]', 'wrongpassword');
    await page.click('button:has-text("Đăng nhập")');

    // Expect an error message from the API
    await expect(page.locator('.error')).toBeVisible();
  });
});
