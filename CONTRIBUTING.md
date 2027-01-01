# Contributing

## Code style

- Follow [PEP 8](https://peps.python.org/pep-0008/) for the general style (indentation, naming, etc.).
- Add type annotations that comply with [PEP 484](https://peps.python.org/pep-0484/).

## Docstrings

- Each **public** module, class, method and function shall have a docstring that complies with [PEP 257](https://peps.python.org/pep-0257/).
- Docstrings shall be written in English, in **reStructuredText (reST)**, the native format of Sphinx `autodoc`.
- Example:
```python
def add(a: int, b: int) -> int:
    """
    Add two integers.

    :param a: First integer.
    :param b: Second integer.

    :returns: Sum of the two integers.
    :rtype: int
    """
    return a + b
```

## Tests

The tests do not need any device, and never open a serial port by default:
```shell
python -m unittest discover -s tests -t .
```
