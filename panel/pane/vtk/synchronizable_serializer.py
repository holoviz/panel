from panel._extensions.vtk.synchronizable_serializer import (
    SERIALIZERS, SynchronizationContext, annotationSerializer,
    arrayTypesMapping, cameraSerializer, colorTransferFunctionSerializer,
    dataArrayShaMapping, dataTableToList, digest, extractAllDataArrays,
    extractRequiredFields, genericActorSerializer, genericMapperSerializer,
    genericPolyDataMapperSerializer, genericProp3DSerializer,
    genericPropSerializer, genericVolumeMapperSerializer, getArrayDescription,
    getJSArrayType, getRangeInfo, getReferenceId, getScalars,
    glyph3DMapperSerializer, hashDataArray, imageDataSerializer,
    imagePropertySerializer, imageSliceMapperSerializer, initializeSerializers,
    javascriptMapping, lookupTableSerializer,
    lookupTableToColorTransferFunction, mergeToPolydataSerializer, pad,
    piecewiseFunctionSerializer, polydataSerializer, propertySerializer,
    registerInstanceSerializer, rendererSerializer, renderWindowSerializer,
    retrieveArrayName, serializeInstance, textureSerializer,
    volumePropertySerializer, wrapId, zipCompression,
)

from .vtk import base64encode as base64Encode

buffer = memoryview
context = None
lookupTableSerializer2 = lookupTableSerializer


def iteritems(d, **kwargs):
    return iter(d.items(**kwargs))


def linspace(start, stop, num):
    delta = (stop - start) / (num - 1)
    return [start + i * delta for i in range(num)]


__all__ = (
    "SERIALIZERS",
    "SynchronizationContext",
    "annotationSerializer",
    "arrayTypesMapping",
    "base64Encode",
    "buffer",
    "cameraSerializer",
    "colorTransferFunctionSerializer",
    "context",
    "dataArrayShaMapping",
    "dataTableToList",
    "digest",
    "extractAllDataArrays",
    "extractRequiredFields",
    "genericActorSerializer",
    "genericMapperSerializer",
    "genericPolyDataMapperSerializer",
    "genericProp3DSerializer",
    "genericPropSerializer",
    "genericVolumeMapperSerializer",
    "getArrayDescription",
    "getJSArrayType",
    "getRangeInfo",
    "getReferenceId",
    "getScalars",
    "glyph3DMapperSerializer",
    "hashDataArray",
    "imageDataSerializer",
    "imagePropertySerializer",
    "imageSliceMapperSerializer",
    "initializeSerializers",
    "iteritems",
    "javascriptMapping",
    "linspace",
    "lookupTableSerializer",
    "lookupTableSerializer2",
    "lookupTableToColorTransferFunction",
    "mergeToPolydataSerializer",
    "pad",
    "piecewiseFunctionSerializer",
    "polydataSerializer",
    "propertySerializer",
    "registerInstanceSerializer",
    "renderWindowSerializer",
    "rendererSerializer",
    "retrieveArrayName",
    "serializeInstance",
    "textureSerializer",
    "volumePropertySerializer",
    "wrapId",
    "zipCompression",
)
