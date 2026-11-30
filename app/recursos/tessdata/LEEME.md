# Datos de idioma para reconocer texto (OCR)

Son los modelos de Tesseract, versión "fast" 4.1.0, tal como los publica el
proyecto Tesseract (https://github.com/tesseract-ocr/tessdata_fast).
Licencia: Apache License 2.0.

| Archivo | Idioma | Tamaño | SHA-256 |
|---|---|---|---|
| `spa.traineddata` | español | 2,2 MB | `6f2e04d02774a18f01bed44b1111f2cd7f3ba7ac9dc4373cd3f898a40ea6b464` |
| `eng.traineddata` | inglés | 3,9 MB | `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2` |

El motor de reconocimiento (Tesseract) ya viene dentro de PyMuPDF; estos
archivos son lo único que hay que añadir para que funcione en español y en
inglés. Los dos son los mismos que trae el paquete `tesseract-ocr-spa` /
`tesseract-ocr-eng` 4.1.0 de Debian y Ubuntu (se comprobó que la huella del
español coincide con la publicada).
