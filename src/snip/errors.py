"""Excepciones comunes de snip."""


class SnipError(Exception):
    """Error previsto que se muestra al usuario sin traza de pila."""


class Cancelled(SnipError):
    """El usuario canceló una operación interactiva."""

    def __init__(self, message: str = "Cancelado.") -> None:
        super().__init__(message)
