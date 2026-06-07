"""
  Traductor JSON simplificado -> XML basado en TP2 Analizador Lexico y Sintactico
  Lee un archivo fuente con formato JSON, realiza el analisis lexico y sintactico y,
  si no hay errores sintacticos, genera un archivo XML de output con la traduccion.

  En caso de errores lexicos o sintacticos:
    - Los imprime en consola (stderr para lexicos, stdout para sintacticos).
    - Aplica Panic Mode con sincronizacion para continuar el analisis.
    - NO genera el archivo XML si hay errores sintacticos.

  Uso:
      python traductor_json_xml.py                          -> fuente.txt -> output.xml
      python traductor_json_xml.py entrada.json             -> output.xml
      python traductor_json_xml.py entrada.json output.xml  -> personalizado
"""

import re
import sys
from pathlib import Path
from dataclasses import dataclass
from typing import List, Optional

#Definicion de tokens a usar en el analisis lexico para el JSON simplificado
TOKENS = [
    #Delimitadores
    ("L_CORCHETE",     re.compile(r"\[")),
    ("R_CORCHETE",     re.compile(r"\]")),
    ("L_LLAVE",        re.compile(r"\{")),
    ("R_LLAVE",        re.compile(r"\}")),
    ("COMA",           re.compile(r",")),
    ("DOS_PUNTOS",     re.compile(r":")),
    #Literales
    ("LITERAL_CADENA", re.compile(r'"(?:[^"\\]|\\.)*"')),#Expresion regular para cadenas JSON que empiecen y terminen con comillas dobles
    ("LITERAL_NUM",    re.compile(r"[0-9]+(?:\.[0-9]+)?(?:(?:e|E)(?:\+|-)?[0-9]+)?")),#Expresion regular para numeros enteros y decimales con notacion cientifica opcional
    #Palabras reservadas — \b es obligatorio para no consumir prefijos de identificadores mas largos (ej: "nullXYZ" no debe tokenizarse como PR_NULL + error)
    ("PR_TRUE",        re.compile(r"(?:true|TRUE)\b")),
    ("PR_FALSE",       re.compile(r"(?:false|FALSE)\b")),
    ("PR_NULL",        re.compile(r"(?:null|NULL)\b")),
]

WHITESPACE = re.compile(r"[ \t\r]+")#Expresion regular para espacios en blanco horizontales (espacio, tabulacion)

#Clase que representa un token con su tipo, lexema y posicionen el texto (linea y columna)
@dataclass
class Token:
    """Unidad lexica: tipo, lexema, numero de linea y columna."""
    tipo:   str
    lexema: str
    linea:  int
    col:    int

    def __repr__(self):
        return f"{self.tipo}({self.lexema!r})@{self.linea}:{self.col}"


#Centinela global de fin de archivo
EOF_TOKEN = Token("EOF", "", -1, -1)

class Lexer:
    """
    Analizador lexico: Recorre el texto completo caracter a caracter, actualiza contadores de 
    linea y columna, y produce tokens con posicion exacta (linea + columna).
    Estrategia de errores:
        Ante un caracter invalido lo reporta en stderr, lo salta y continua
        tokenizando el resto del archivo (no aborta ante el primer error).
    """
    def __init__(self, texto: str):#Inicializa el lexer con el texto de entrada y establece la posicion inicial
        self.texto     = texto
        self.pos       = 0
        self.linea     = 1
        self.col       = 1
        self.n         = len(texto)
        self.errores: List[str] = []

    def _avanzar_whitespace(self):#Funcion que avanza espacios horizontales en blanco y actualiza el contador de columna
        m = WHITESPACE.match(self.texto, self.pos)
        if not m:
            return
        self.col += m.end() - self.pos
        self.pos  = m.end()

    def _avanzar_newline(self):#Consume un salto de linea (\n) y actualiza linea/columna
        self.pos   += 1
        self.linea += 1
        self.col    = 1

    def tokenizar_todo(self) -> List[Token]:
        """
        Recorre el texto completo y devuelve la lista de todos los tokens, incluyendo el token EOF al final.
        Los caracteres invalidos se reportan en stderr y se saltan; los errores quedan registrados en self.errores.
        """
        tokens: List[Token] = []

        while self.pos < self.n:
            self._avanzar_whitespace() #Saltar espacios horizontales en blanco
            if self.pos >= self.n:
                break

            if self.texto[self.pos] == "\n":#Saltar saltos de linea (actualizando contadores)
                self._avanzar_newline()
                continue

            #Intentar reconocer un token valido
            reconocido = False
            for nombre, patron in TOKENS:
                m = patron.match(self.texto, self.pos)
                if m:
                    lexema = m.group(0)
                    tokens.append(Token(nombre, lexema, self.linea, self.col))

                    #Actualizar posicion y columna (los tokens no contienen \n)
                    self.col += len(lexema)
                    self.pos  = m.end()
                    reconocido = True
                    break

            #Error lexico: caracter invalido
            if not reconocido:
                char_invalido = self.texto[self.pos]
                msg = (f"[ERROR LEXICO] Linea {self.linea} Col {self.col}: "
                       f"caracter inesperado {char_invalido!r}")
                self.errores.append(msg)
                print(msg, file=sys.stderr)
                self.col += 1
                self.pos += 1   #saltar el caracter y continuar

        #EOF explicito al final
        tokens.append(Token("EOF", "", self.linea, self.col))
        return tokens

class Traductor:
    """
    Parser descendente recursivo con traduccion a XML includia
    Cada metodo recibe un 'nivel' (indentacion del tag que va a generar) y un
    'tag_externo' (nombre del tag XML que envolvera este elemento).
    """

    FIRST_ELEMENT    = {"L_LLAVE", "L_CORCHETE"}
    FIRST_ATTR_VALUE = {
        "L_LLAVE", "L_CORCHETE",
        "LITERAL_CADENA", "LITERAL_NUM",
        "PR_TRUE", "PR_FALSE", "PR_NULL",
    }

    #Conjuntos de sincronizacion por no-terminal (Panic Mode)
    #Cada conjunto contiene los tokens "seguros" donde el parser puede retomar el analisis luego de descartar tokens tras un error.
    SYNC = {
        "json":            {"EOF"},
        "element":         {"R_CORCHETE", "R_LLAVE", "COMA", "EOF"},
        "array":           {"R_CORCHETE", "R_LLAVE", "COMA", "EOF"},
        "element_list":    {"R_CORCHETE", "EOF"},
        "object":          {"R_CORCHETE", "R_LLAVE", "COMA", "EOF"},
        "attributes_list": {"R_LLAVE", "EOF"},
        "attribute":       {"COMA", "R_LLAVE", "EOF"},
        "attribute_name":  {"DOS_PUNTOS", "R_LLAVE", "EOF"},
        "attribute_value": {"COMA", "R_LLAVE", "R_CORCHETE", "EOF"},
    }

    def __init__(self, tokens: List[Token]):
        self._tokens  = tokens
        self._pos     = 0
        self._errores: List[str] = []

    #Funciones de uso interno para manejo de tokens, consumo y errores
    @property
    def _actual(self) -> Token:
        """
        Devuelve el token actual(look-ahead de 1 simbolo) o EOF_TOKEN si se ha llegado al final de la lista de tokens.
        """
        if self._pos < len(self._tokens):
            return self._tokens[self._pos]
        return EOF_TOKEN

    def _consumir(self, tipo_esperado: str) -> Optional[Token]:
        """
        Verifica que el token actual sea del tipo esperado y avanza el cursor.
        Si no coincide, registra un error sintactico y devuelve False sin avanzar (el token queda disponible para sincronizacion).
        """
        tok = self._actual
        if tok.tipo == tipo_esperado:
            self._pos += 1
            return tok #Retorna el token consumido para que el metodo que lo llama pueda usar su lexema o posicion si lo necesita
        #Construir mensaje de error con posicion precisa
        pos_str = (f"Linea {tok.linea} Col {tok.col}"
                   if tok.tipo != "EOF" else "fin de archivo")
        self._errores.append(
            f"[ERROR SINTACTICO] {pos_str}: "
            f"se esperaba '{tipo_esperado}' "
            f"pero se encontro '{tok.tipo}' ({tok.lexema!r})"
        )
        return None

    def _sincronizar(self, non_terminal: str):
        """
        Panic Mode: descarta tokens hasta encontrar uno en el conjunto de sincronizacion del no-terminal dado (o EOF).
        """
        sync_set = self.SYNC.get(non_terminal, {"EOF"})
        while self._actual.tipo not in sync_set:
            self._pos += 1

    def _error(self, non_terminal: str, esperados: str):
        """
        Registra un error de token inesperado y activa Panic Mode para el no-terminal indicado.
        """
        tok     = self._actual
        pos_str = (f"Linea {tok.linea} Col {tok.col}"
                   if tok.tipo != "EOF" else "fin de archivo")
        self._errores.append(
            f"[ERROR SINTACTICO] {pos_str}: "
            f"token inesperado '{tok.tipo}' ({tok.lexema!r}) "
            f"al analizar <{non_terminal}>. "
            f"Se esperaba: {esperados}"
        )
        self._sincronizar(non_terminal)

    @staticmethod
    def _t(nivel: int) -> str:
        """Retorna 'nivel' tabs."""
        return "\t" * nivel

    @staticmethod
    def _nombre_tag(lexema: str) -> str:
        """
        Genera un nombre de tag XML a partir del lexema de un token LITERAL_CADENA, 
        quitando las comillas dobles.
        """
        return lexema.strip('"')

    #Punto de entrada para la traduccion: llama a la regla inicial
    def traducir(self) -> Optional[str]:
        """Retorna el XML generado, o None si hubo errores sintacticos."""
        xml = self._json()
        return xml if not self._errores else None

    #Reglas gramaticales con acciones semanticas
    def _json(self) -> str:
        """json => element EOF"""
        resultado = ""
        if self._actual.tipo in self.FIRST_ELEMENT:
            #El elemento raiz no tiene tag envolvente externo (tag=None) y comienza en nivel 0
            resultado = self._element(nivel=0, tag=None)
        else:
            self._error("json", "'{' para objeto  o  '[' para array")
            #Recuperacion: si tras sincronizar hay un element, se debe procesarlo
            if self._actual.tipo in self.FIRST_ELEMENT:
                resultado = self._element(nivel=0, tag=None)
        #Verificar EOF estricto (no se permiten tokens extra luego del elemento raiz)
        if self._actual.tipo != "EOF":
            tok = self._actual
            self._errores.append(
                f"[ERROR SINTACTICO] Linea {tok.linea} Col {tok.col}: "
                f"tokens extra luego del elemento raiz: "
                f"'{tok.tipo}' ({tok.lexema!r})"
            )
        return resultado

    def _element(self, nivel: int, tag: Optional[str]) -> str:
        """
        Realiza el dispatch al tipo de elemento segun el token actual, que puede ser 
        un object, array o terminal.
        """
        if self._actual.tipo == "L_LLAVE":
            return self._object(nivel, tag)
        elif self._actual.tipo == "L_CORCHETE":
            return self._array(nivel, tag)
        else:
            self._error("element", "'{' para objeto  o  '[' para array")
            return ""

    def _object(self, nivel: int, tag: Optional[str]) -> str:
        """
        Genera el XML para un objeto JSON, que puede ser un objeto vacio {} o un objeto con atributos { attribute-list }.
        El tag envolvente del objeto se determina por el parametro 'tag' 
        El contenido del objeto se genera a partir de su lista de atributos, con cada atributo en una nueva linea e indentado segun el nivel del tag envolvente.
        """
        self._consumir("L_LLAVE")

        #Objeto vacio {}
        if self._actual.tipo == "R_LLAVE":
            self._consumir("R_LLAVE")
            if tag:
                return f"{self._t(nivel)}<{tag}></{tag}>"
            return ""

        if self._actual.tipo == "LITERAL_CADENA":
            #Objeto raiz (tag=None): atributos en nivel=0 para que los tags
            #de sus valores element queden en nivel=0 (sin indentacion extra).
            #Objeto con tag (item u otro): atributos en nivel+1.
            nivel_attrs = nivel if tag is None else nivel + 1
            contenido = self._attributes_list(nivel_attrs)
        else:
            self._error("object",
                        "'}' para objeto vacio  o  cadena como nombre de atributo")
            contenido = ""

        if not self._consumir("R_LLAVE"):
            self._sincronizar("object")
            if self._actual.tipo == "R_LLAVE":
                self._pos += 1

        if tag:
            #Objeto con tag envolvente: <tag>\n  contenido\n</tag>
            return (f"{self._t(nivel)}<{tag}>\n"
                    f"{contenido}\n"
                    f"{self._t(nivel)}</{tag}>")
        else:
            #Objeto raiz: sin tag envolvente, solo el contenido
            return contenido

    def _attributes_list(self, nivel: int) -> str:
        """
        Devuelve el XML generado por la lista de atributos de un objeto, con cada atributo 
        en una nueva linea y correctamente indentado.
        """
        partes = [self._attribute(nivel)]

        while self._actual.tipo == "COMA":
            self._consumir("COMA")
            if self._actual.tipo == "LITERAL_CADENA":
                partes.append(self._attribute(nivel))
            else:
                self._error("attributes_list",
                            "cadena como nombre de atributo luego de la coma")
                if self._actual.tipo == "LITERAL_CADENA":
                    partes.append(self._attribute(nivel))

        return "\n".join(p for p in partes if p)

    def _attribute(self, nivel: int) -> str:
        """
        Genera el XML para un atributo de un objeto, que tiene la forma:
        attribute => attribute_name : attribute_value
        """
        tok_nombre = self._actual
        if tok_nombre.tipo != "LITERAL_CADENA":
            self._error("attribute_name",
                        "cadena entre comillas dobles como nombre de atributo")
            return ""

        self._consumir("LITERAL_CADENA")
        nombre = self._nombre_tag(tok_nombre.lexema)

        if not self._consumir("DOS_PUNTOS"):
            self._sincronizar("attribute")
            return ""

        return self._attribute_value(nivel, nombre)

    def _attribute_value(self, nivel: int, nombre: str) -> str:
        """
        Devuelve el XML para el valor de un atributo, que puede ser un object, array 
        o terminal (cadena, numero, true, false, null)
        """
        if self._actual.tipo in self.FIRST_ELEMENT:
            # El element recibe 'nivel' para que su tag quede bien indentado
            return self._element(nivel, tag=nombre)

        elif self._actual.tipo in self.FIRST_ATTR_VALUE:
            tok = self._actual
            self._pos += 1
            return f"{self._t(nivel)}<{nombre}>{tok.lexema}</{nombre}>"

        else:
            self._error("attribute_value",
                        "objeto, array, cadena, numero, true, false o null")
            return ""

    def _array(self, nivel: int, tag: Optional[str]) -> str:
        """
        Hace el dispatch al tipo de array segun el token actual, que puede ser un 
        array vacio [] o un array con elementos [ element-list ].
        """
        self._consumir("L_CORCHETE")

        #Array vacio []
        if self._actual.tipo == "R_CORCHETE":
            self._consumir("R_CORCHETE")
            if tag:
                return f"{self._t(nivel)}<{tag}></{tag}>"
            return ""

        if self._actual.tipo in self.FIRST_ELEMENT:
            #Los items van en nivel+1
            items = self._element_list(nivel + 1)
        else:
            self._error("array",
                        "']' para array vacio  o  '{' / '[' para un elemento")
            items = ""

        if not self._consumir("R_CORCHETE"):
            self._sincronizar("array")
            if self._actual.tipo == "R_CORCHETE":
                self._pos += 1

        if tag:
            if items:
                return (f"{self._t(nivel)}<{tag}>\n"
                        f"{items}\n"
                        f"{self._t(nivel)}</{tag}>")
            else:
                return f"{self._t(nivel)}<{tag}></{tag}>"
        else:
            return items

    def _element_list(self, nivel: int) -> str:
        """
        Devuelve el XML generado por la lista de elementos de un array, con cada elemento en 
        una nueva linea e indentado segun el nivel del tag envolvente del array.
        """
        partes = [self._element(nivel, tag="item")]

        while self._actual.tipo == "COMA":
            self._consumir("COMA")
            if self._actual.tipo in self.FIRST_ELEMENT:
                partes.append(self._element(nivel, tag="item"))
            else:
                self._error("element_list",
                            "'{' o '[' para un elemento luego de la coma")
                if self._actual.tipo in self.FIRST_ELEMENT:
                    partes.append(self._element(nivel, tag="item"))

        return "\n".join(p for p in partes if p)

    # Reporte
    def reportar_errores(self):
        """Imprime en stdout el resultado del analisis sintactico."""
        sep = "=" * 62
        if not self._errores:
            print(sep)
            print("  RESULTADO: Fuente sintacticamente CORRECTO")
            print(sep)
        else:
            print(sep)
            print(f"  RESULTADO: {len(self._errores)} error(es) encontrado(s)")
            print(sep)
            for err in self._errores:
                print(" ", err)
            print(sep)


def main():
    archivo_entrada = "fuente.txt"
    archivo_salida  = "output.xml"

    if len(sys.argv) >= 2:
        archivo_entrada = sys.argv[1]
    if len(sys.argv) >= 3:
        archivo_salida = sys.argv[2]

    path_entrada = Path(archivo_entrada)
    if not path_entrada.exists():
        print(f"[ERROR] No se encontro el archivo: '{archivo_entrada}'",
              file=sys.stderr)
        sys.exit(1)

    print(f"\nTraduciendo: {path_entrada} -> {archivo_salida}")
    print("-" * 62)

    #Fase 1: Se realiza el Analisis Lexico
    lexer  = Lexer(path_entrada.read_text(encoding="utf-8"))
    tokens = lexer.tokenizar_todo()

    if lexer.errores:
        print(f"  Errores lexicos   : {len(lexer.errores)}")
        print("  (el analisis sintactico continua sobre los tokens validos)")
    else:
        print("  Analisis lexico   : OK")

    # Fase 2+3: Analisis Sintactico + Traduccion dirigida por sintaxis
    traductor  = Traductor(tokens)
    xml_result = traductor.traducir()
    traductor.reportar_errores()

    if xml_result is not None:
        Path(archivo_salida).write_text(xml_result + "\n\n", encoding="utf-8")
        print(f"  Archivo generado  : {archivo_salida}")
        sys.exit(0)
    else:
        print("  Archivo XML NO generado por errores sintacticos.")
        sys.exit(1)


if __name__ == "__main__":
    main()
