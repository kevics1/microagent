# Python Debug Helper

When debugging Python code, follow this sequence:
1. Read the file and identify the error line
2. Check variable types with print() or type()
3. Trace the call stack mentally
4. Fix the root cause, not the symptom
5. Run the code to verify the fix

Common Python pitfalls:
- Mutable default arguments (use None + if)
- Off-by-one in range/slice
- Encoding issues (always specify encoding="utf-8")
