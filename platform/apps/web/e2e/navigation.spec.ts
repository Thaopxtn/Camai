import { test, expect } from '@playwright/test';

test.describe('Navigation', () => {
  test('should not show navigation sidebar if not logged in', async ({ page }) => {
    await page.goto('/');
    
    // The sidebar should not be present
    await expect(page.locator('.sidebar')).toHaveCount(0);
  });
});
