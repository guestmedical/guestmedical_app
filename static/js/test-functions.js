// Script de prueba para verificar errores de JavaScript
console.log('=== INICIANDO PRUEBA DE JAVASCRIPT ===');

// Verificar si las funciones existen
console.log('loadShifts:', typeof loadShifts);
console.log('toggleJourney:', typeof toggleJourney);
console.log('checkJourneyStatus:', typeof checkJourneyStatus);

// Probar las funciones básicas
try {
    if (typeof loadShifts === 'function') {
        console.log('✓ loadShifts está definida');
    } else {
        console.log('✗ loadShifts NO está definida');
    }
} catch (error) {
    console.log('✗ Error con loadShifts:', error);
}

try {
    if (typeof toggleJourney === 'function') {
        console.log('✓ toggleJourney está definida');
    } else {
        console.log('✗ toggleJourney NO está definida');
    }
} catch (error) {
    console.log('✗ Error con toggleJourney:', error);
}

try {
    if (typeof checkJourneyStatus === 'function') {
        console.log('✓ checkJourneyStatus está definida');
    } else {
        console.log('✗ checkJourneyStatus NO está definida');
    }
} catch (error) {
    console.log('✗ Error con checkJourneyStatus:', error);
}

console.log('=== FIN DE PRUEBA ===');









