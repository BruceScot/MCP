package kbe.fakesoa;

import com.teamcenter.soa.client.model.ErrorStack;
import com.teamcenter.soa.client.model.ModelObject;
import com.teamcenter.soa.client.model.ServiceData;
import java.util.ArrayList;
import java.util.List;

public class FakeServiceData implements ServiceData {
    public final List<ModelObject> plain = new ArrayList<>();
    public final List<ModelObject> created = new ArrayList<>();
    public final List<String> deleted = new ArrayList<>();
    public final List<ErrorStack> errors = new ArrayList<>();

    public FakeServiceData error(String message) {
        errors.add(new ErrorStack(message));
        return this;
    }

    public int sizeOfPlainObjects() {
        return plain.size();
    }

    public ModelObject getPlainObject(int index) {
        return plain.get(index);
    }

    public int sizeOfCreatedObjects() {
        return created.size();
    }

    public ModelObject getCreatedObject(int index) {
        return created.get(index);
    }

    public int sizeOfDeletedObjects() {
        return deleted.size();
    }

    public String getDeletedObject(int index) {
        return deleted.get(index);
    }

    public int sizeOfPartialErrors() {
        return errors.size();
    }

    public ErrorStack getPartialError(int index) {
        return errors.get(index);
    }
}
