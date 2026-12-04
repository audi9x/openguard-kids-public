import js from '@eslint/js';
import tseslint from 'typescript-eslint';
export default tseslint.config(
  { ignores: ['node_modules/**', 'dist/**', 'ui-review/**'] },
  {
    files: ['src/**/*.{ts,tsx}'], extends: [js.configs.recommended, ...tseslint.configs.recommended],
    rules: {
      'no-restricted-syntax': ['error', {
        selector: 'CallExpression[callee.name=/^set[A-Z]/] > :matches(ArrowFunctionExpression, FunctionExpression) MemberExpression[property.name=/^(currentTarget|target)$/][object.name=/^(event|evt|e)$/]',
        message: 'Đọc giá trị từ event trước khi gọi hàm cập nhật state.',
      }],
    },
  },
);
