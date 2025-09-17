## 🧩 Style de code

- Respecter [PEP 8](https://peps.python.org/pep-0008/) pour le style général (indentation, nommage, etc.).
- Ajouter des annotations de type conformes à [PEP 484](https://peps.python.org/pep-0484/).

## 📚 Docstrings

- Chaque module, classe, méthode et fonction **publique** doit avoir une docstring conforme à [PEP 257](https://peps.python.org/pep-0257/).
- Les docstrings doivent être écrites au **format reStructuredText (reST)**, compris nativement par Sphinx `autodoc`.
- Exemple :
```python
def add(a: int, b: int) -> int:
    """
    Additionne deux entiers.

    :param a: Le premier entier.
    :type a: int
    :param b: Le second entier.
    :type b: int
    :return: La somme des deux entiers.
    :rtype: int
    """
    return a + b
