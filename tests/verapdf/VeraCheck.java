// Checks PDF files against a PDF/A flavour with veraPDF (only for the tests).
// Use: java -cp "<veraPDF jars>/*" VeraCheck.java 2b file.pdf...
// Prints PASS or FAIL for each file, and each rule broken; exits 1 if any fails.
import java.io.FileInputStream;
import java.util.*;
import org.verapdf.gf.foundry.VeraGreenfieldFoundryProvider;
import org.verapdf.pdfa.Foundries;
import org.verapdf.pdfa.PDFAParser;
import org.verapdf.pdfa.PDFAValidator;
import org.verapdf.pdfa.flavours.PDFAFlavour;
import org.verapdf.pdfa.results.TestAssertion;
import org.verapdf.pdfa.results.ValidationResult;

public class VeraCheck {
    public static void main(String[] args) throws Exception {
        VeraGreenfieldFoundryProvider.initialise();
        PDFAFlavour flavour = PDFAFlavour.fromString(args[0]);
        boolean all = true;
        for (int i = 1; i < args.length; i++) {
            try (PDFAParser parser = Foundries.defaultInstance().createParser(new FileInputStream(args[i]), flavour);
                 PDFAValidator validator = Foundries.defaultInstance().createValidator(flavour, false)) {
                ValidationResult result = validator.validate(parser);
                Map<String, Integer> failed = new TreeMap<>();
                Map<String, String> why = new HashMap<>();
                for (TestAssertion a : result.getTestAssertions()) {
                    if (a.getStatus() != TestAssertion.Status.FAILED) continue;
                    String id = a.getRuleId().getClause() + "-" + a.getRuleId().getTestNumber();
                    failed.merge(id, 1, Integer::sum);
                    why.putIfAbsent(id, a.getMessage() + " @ " + a.getLocation().getContext());
                }
                System.out.println((result.isCompliant() ? "PASS " : "FAIL ") + args[i]);
                for (String id : failed.keySet())
                    System.out.println("  " + id + " x" + failed.get(id) + ": " + why.get(id));
                all &= result.isCompliant();
            }
        }
        System.exit(all ? 0 : 1);
    }
}
